"""Host-side search and execution refusals for one installed candidate.

Each vector runs in an isolated synthetic SQLite fixture inside a child of the
non-editable candidate. The child drives the byte-pinned consumer and reports
only redacted keys, projections, counts, booleans, host-internal exception
class names and committed-state digests. The parent owns every oracle.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import platform
import sqlite3
import sys
import threading
from collections.abc import Callable, Generator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Protocol, cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

import traversal_lab_inputs as lab_inputs  # noqa: E402
from traversal_result_runner import _business_state, _inject_canaries  # noqa: E402  # pyright: ignore[reportPrivateUsage]

import codology.host.read.link as link_module  # noqa: E402
import codology.read.link_query as query_module  # noqa: E402
from codology import DefinitionKey, LinkRouteDiscoveryLimits, LinkTraversalLimits, OrderBy  # noqa: E402
from codology.adapters.sqlite.link_routes import SQLiteLinkRouteAdapter  # noqa: E402
from codology.adapters.sqlite.provider import SQLiteProvider  # noqa: E402
from codology.host.authority.keys import HostKeyRegistry  # noqa: E402
from codology.host.authority.login import LoginIdentity  # noqa: E402
from codology.host.authority.policy import HostPolicyAuthority  # noqa: E402
from codology.host.authority.session import SessionRegistry  # noqa: E402
from codology.host.authority.store import AuthorityStore  # noqa: E402
from codology.host.read.authority import (  # noqa: E402
    HostLinkGrant,
    HostReadAuthority,
    HostReadResource,
)
from codology.host.read.governed_read import GovernedReader  # noqa: E402
from codology.host.read.link import HostLinkReadToolset, LinkReadContract, LinkReadResource  # noqa: E402
from codology.read.mapping import ResourceBinding  # noqa: E402
from codology.read.typed_object import KeyEntry  # noqa: E402
from conformance.links import prove_link_mapping  # noqa: E402
from examples.governed_read import consumer, mapping, model, wiring  # noqa: E402
from examples.governed_read.model import DomainSpec  # noqa: E402

VECTORS = (
    "ambiguity",
    "no_path_missing",
    "no_path_denied",
    "discovery_depth_limit",
    "execution_row_limit",
    "discovery_cancel",
    "execution_cancel",
    "lab_internal_non_ambiguity",
    "lab_internal_explicit_refused",
    "lab_cycle_explicit_refused",
    "lab_cycle_only_no_path",
    "unexported_link_phase",
)
_LIBRARY_VECTORS = frozenset(VECTORS[:7])
_LAB_VECTORS = frozenset(VECTORS[7:11])
_REFUSAL = "the requested read is not available."
_LIB_TABLES = ("lib_members", "lib_loans", "lib_reservations", "lib_books")
_REMAPPED_LIB_TABLES = (
    "member_record_v2",
    "loan_record_v2",
    "reservation_record_v2",
    "book_record_v2",
)
_LAB_TABLES = ("lab_alphas", "lab_betas")
_DENIED_GRANTS = (
    ("edge", model.MEMBER.identity, "loans"),
    ("edge", model.LOAN.identity, "book"),
)


@contextmanager
def _reasons() -> Generator[list[str]]:
    """Record bounded engine exception class names on the host side only."""
    observed: list[str] = []
    patches = (
        (link_module, "plan_link_route"),
        (link_module, "discover_link_route"),
        (query_module, "execute_link_route"),
    )
    wrappers: list[tuple[object, str, Callable[..., object]]] = []
    for module, name in patches:
        original = cast(Callable[..., object], getattr(module, name))

        def wrapped(
            *arguments: object,
            original: Callable[..., object] = original,
            **keywords: object,
        ) -> object:
            try:
                return original(*arguments, **keywords)
            except Exception as exc:
                observed.append(type(exc).__name__)
                raise

        setattr(module, name, wrapped)
        wrappers.append((module, name, original))
    try:
        yield observed
    finally:
        for module, name, original in wrappers:
            setattr(module, name, original)


@contextmanager
def _business_fetches(tables: tuple[str, ...]) -> Generator[dict[str, int]]:
    """Count SELECTs on mapped tables, excluding schema metadata reads."""
    counter: dict[str, int] = {"rows": 0}
    original: Callable[..., sqlite3.Connection] = sqlite3.connect

    def traced(*arguments: object, **keywords: object) -> sqlite3.Connection:
        connection = original(*arguments, **keywords)

        def trace(sql: str) -> None:
            lowered = sql.lower()
            if "sqlite_master" in lowered or "select" not in lowered:
                return
            if any(
                f'"{table}"' in lowered or f" {table} " in lowered or f" {table}." in lowered
                for table in tables
            ):
                counter["rows"] += 1

        connection.set_trace_callback(trace)
        return connection

    sqlite3.connect = traced  # type: ignore[assignment]
    try:
        yield counter
    finally:
        sqlite3.connect = original  # type: ignore[assignment]


def _grant(authority: AuthorityStore, operation: str, definition: str, action: str) -> None:
    authority.grant_permission(
        wiring.SUBJECT,
        mapping.TENANT,
        operation,
        definition,
        action,
        mapping.SCOPE,
        actor="operator",
    )


def _seed_keys(
    keys: HostKeyRegistry, database: Path, bindings: tuple[ResourceBinding, ...]
) -> None:
    """Register the lab's real tenant/key pairs before any consumer call."""
    with closing(sqlite3.connect(database)) as connection:
        for binding in bindings:
            table = str(binding.table).replace('"', '""')
            tenant_column = str(binding.tenant_column).replace('"', '""')
            key_column = str(binding.key_column).replace('"', '""')
            definition = DefinitionKey(binding.identity, binding.version)
            rows = connection.execute(
                f'SELECT DISTINCT "{tenant_column}", "{key_column}" '
                f'FROM "{table}" ORDER BY "{tenant_column}", "{key_column}"'
            ).fetchall()
            for tenant, key in rows:
                keys.issue(KeyEntry(definition, str(tenant), str(key)))


def _lab_host(root: Path) -> wiring.ExampleHost:
    """Assemble the synthetic lab host without using the pinned domain wiring."""
    root.mkdir(parents=True, exist_ok=True)
    authority = AuthorityStore(root / "lab-authority.sqlite3")
    authority.initialize()
    authority.create_account(
        wiring.SUBJECT,
        wiring.ACCOUNT_EMAIL,
        actor="operator",
        credential_hash="local-test-hash",
    )
    authority.create_tenant(mapping.TENANT, "Guide tenant", actor="operator")
    authority.add_membership(wiring.SUBJECT, mapping.TENANT, actor="operator")
    for definition, fields in (
        (lab_inputs.LAB_ALPHA, ("label",)),
        (lab_inputs.LAB_BETA, ("label", "rank")),
    ):
        _grant(authority, "query", definition.identity, "read")
        _grant(authority, "projection", definition.identity, "projection")
        for field in fields:
            _grant(authority, "projection", definition.identity, field)
    target = lab_inputs.LAB_BETA.identity
    for operation, action in (
        ("predicate", "predicate"),
        ("order", "order"),
        ("order", "rank"),
        ("count", "count"),
        ("cursor", "cursor"),
    ):
        _grant(authority, operation, target, action)
    for definition, name in (
        (lab_inputs.LAB_ALPHA, "alpha_to_beta"),
        (lab_inputs.LAB_ALPHA, "alpha_internal"),
        (lab_inputs.LAB_BETA, "beta_to_alpha"),
    ):
        _grant(authority, "edge", definition.identity, name)

    database = lab_inputs.build_lab_database(root)
    proof = prove_link_mapping(lab_inputs.LAB_DECLARATIONS, lab_inputs.LAB_BINDINGS, database)
    provider = SQLiteProvider(database, model.SESSION, lab_inputs.LAB_BINDINGS)
    keys = HostKeyRegistry(provider, (lab_inputs.LAB_ALPHA, lab_inputs.LAB_BETA))
    _seed_keys(keys, database, lab_inputs.LAB_BINDINGS)
    adapter = SQLiteLinkRouteAdapter(provider, proof)
    resources = (
        HostReadResource(
            lab_inputs.LAB_ALPHA,
            "guide.lab_alpha.read",
            (mapping.SCOPE,),
            frozenset({"projection"}),
            {"projection": ("label",)},
        ),
        HostReadResource(
            lab_inputs.LAB_BETA,
            "guide.lab_beta.read",
            (mapping.SCOPE,),
            frozenset({"projection", "predicate", "order", "count", "cursor"}),
            {"projection": ("label", "rank"), "order": ("rank",)},
        ),
    )
    links = (
        HostLinkGrant(lab_inputs.LAB_ALPHA, "alpha_to_beta", lab_inputs.LAB_BETA, (mapping.SCOPE,)),
        HostLinkGrant(
            lab_inputs.LAB_ALPHA, "alpha_internal", lab_inputs.LAB_BETA, (mapping.SCOPE,)
        ),
        HostLinkGrant(lab_inputs.LAB_BETA, "beta_to_alpha", lab_inputs.LAB_ALPHA, (mapping.SCOPE,)),
    )
    read_authority = HostReadAuthority(resources, links, ())
    registry = SessionRegistry(authority)
    ticket = registry.open(
        LoginIdentity(wiring.SUBJECT, 1),
        tenant=mapping.TENANT,
        child=wiring.CHILD,
        channel=wiring.CHANNEL,
    )
    grants = registry.authorize(ticket, child=wiring.CHILD, channel=wiring.CHANNEL)
    policy = HostPolicyAuthority(registry)
    link_resources = (
        LinkReadResource(lab_inputs.LAB_ALPHA, lab_inputs.LabAlpha, ("label",)),
        LinkReadResource(lab_inputs.LAB_BETA, lab_inputs.LabBeta, ("label", "rank")),
    )
    limits = LinkTraversalLimits(4, 64, 16, 100_000, 10.0)
    discovery_limits = LinkRouteDiscoveryLimits(4, 64, 100_000, 10.0)
    contract = LinkReadContract(
        authority=read_authority,
        keys=keys,
        provider=provider,
        graph=proof.graph,
        adapter=adapter,
        resources=link_resources,
        limits=limits,
        discovery_limits=discovery_limits,
        order=OrderBy("rank"),
        mapping_fingerprint=proof.ddl_digest,
    )
    tools = HostLinkReadToolset(contract)
    tools.bind(ticket, child=wiring.CHILD, channel=wiring.CHANNEL, policy=policy)
    spec = DomainSpec(
        name="lab",
        declarations=lab_inputs.LAB_DECLARATIONS,
        definitions=(lab_inputs.LAB_ALPHA, lab_inputs.LAB_BETA),
        source=lab_inputs.LAB_ALPHA,
        middle=lab_inputs.LAB_BETA,
        target=lab_inputs.LAB_BETA,
        links=("alpha_to_beta",),
        alternate=None,
        alternate_middle=None,
        no_path_source=lab_inputs.LAB_BETA,
        no_path_target=lab_inputs.LAB_BETA,
        projection=lab_inputs.lab_projection(),
        order="rank",
    )
    return wiring.ExampleHost(
        spec=spec,
        layout="primary",
        database=database,
        authority=authority,
        key_registry=keys,
        registry=registry,
        policy=policy,
        session=ticket,
        grants=grants,
        read_authority=read_authority,
        link_tools=tools,
        reader=GovernedReader(tools, grants),
        function_tools=None,
        limits=limits,
        discovery_limits=discovery_limits,
        fingerprint=proof.ddl_digest,
    )


def _constrained(
    host: wiring.ExampleHost,
    *,
    limits: LinkTraversalLimits | None = None,
    discovery: LinkRouteDiscoveryLimits | None = None,
) -> tuple[wiring.ExampleHost, consumer.GovernedReadConsumer]:
    """Build a fresh host contract and session with tighter host-side bounds."""
    contract = dataclasses.replace(
        host.link_tools._contract,  # pyright: ignore[reportPrivateUsage]
        limits=limits if limits is not None else host.limits,
        discovery_limits=discovery if discovery is not None else host.discovery_limits,
    )
    tools = HostLinkReadToolset(contract)
    ticket = host.registry.open(
        LoginIdentity(wiring.SUBJECT, 1),
        tenant=mapping.TENANT,
        child=wiring.CHILD,
        channel=wiring.CHANNEL,
    )
    grants = host.registry.authorize(ticket, child=wiring.CHILD, channel=wiring.CHANNEL)
    tools.bind(ticket, child=wiring.CHILD, channel=wiring.CHANNEL, policy=host.policy)
    bound = dataclasses.replace(host, link_tools=tools, reader=GovernedReader(tools, grants))
    return bound, consumer.GovernedReadConsumer(bound)


class _RevisionRow(Protocol):
    """The host row projection needed to cross-check consumer revisions."""

    @property
    def revision(self) -> int: ...


def _page_view(
    page: consumer.LinkPage, reference: Callable[[], object] | None
) -> dict[str, object]:
    rows: list[dict[str, object]] = [
        {"key": row.key, "fields": dict(row.fields)} for row in page.rows
    ]
    if reference is not None:
        host_page = cast(consumer.LinkPage, reference())
        if tuple(row.key for row in page.rows) != tuple(row.key for row in host_page.rows):
            raise AssertionError("consumer page disagrees with the host read")
        host_rows = cast(Sequence[_RevisionRow], host_page.rows)
        revisions = [host_row.revision for host_row in host_rows]
        for row, revision in zip(rows, revisions, strict=True):
            row["revision"] = revision
    return {
        "refused": False,
        "rows": rows,
        "count": page.count,
        "has_cursor": page.next_cursor is not None,
    }


def _record(
    name: str,
    host: wiring.ExampleHost,
    invoke: Callable[[], object],
    tables: tuple[str, ...],
    reference: Callable[[], object] | None = None,
) -> dict[str, object]:
    """Capture one real call with refusal, bounded reason, fetch count and state."""
    before = _business_state(host.database)
    with _business_fetches(tables) as counter, _reasons() as reasons:
        try:
            outcome = invoke()
        except consumer.RouteUnavailable:
            view: dict[str, object] = {
                "refused": True,
                "refusal": _REFUSAL,
                "rows": None,
                "count": None,
                "has_cursor": None,
            }
        else:
            view = _page_view(cast(consumer.LinkPage, outcome), reference)
    return {
        "name": name,
        "view": view,
        "reasons": list(reasons),
        "business_fetches": counter["rows"],
        "state_before": before,
        "state_after": _business_state(host.database),
    }


def _grant_present(host: wiring.ExampleHost, grant: tuple[str, str, str]) -> bool:
    live = host.authority.authority_for(wiring.SUBJECT, mapping.TENANT)
    if live is None:
        return False
    operation, definition, action = grant
    return any(
        item.operation == operation
        and item.definition == definition
        and item.action == action
        and item.scope == mapping.SCOPE
        for item in live.permissions
    )


def _library_vector(vector: str, spec: DomainSpec, layout: str, root: Path) -> dict[str, object]:
    fixture = root / vector
    host = wiring.build(fixture, spec, layout=layout, alternate=vector == "ambiguity")
    _inject_canaries(host.database, spec, layout)
    reader = consumer.GovernedReadConsumer(host)
    tables = _LIB_TABLES if layout == "primary" else _REMAPPED_LIB_TABLES

    def by_name(name: str) -> Callable[[], object]:
        if name == "discovered":
            return lambda: reader.read(spec.source, target=spec.target)
        if name == "explicit_loans":
            return lambda: reader.read(spec.source, links=("loans", "book"))
        if name == "explicit_reservations":
            return lambda: reader.read(spec.source, links=("reservations", "book"))
        raise ValueError("unknown call name")

    calls: list[dict[str, object]] = []
    detail: dict[str, object] = {}
    if vector == "ambiguity":
        for name in ("discovered", "explicit_loans", "explicit_reservations"):
            reference: Callable[[], object] | None = None
            if name != "discovered":
                selected = (
                    ("loans", "book") if name == "explicit_loans" else ("reservations", "book")
                )

                def host_read(selected: tuple[str, str] = selected) -> object:
                    return host.reader.read(spec.source, links=selected)

                reference = host_read
            calls.append(_record(name, host, by_name(name), tables, reference))
    elif vector == "no_path_missing":
        calls.append(
            _record(
                "no_path",
                host,
                lambda: reader.read(spec.no_path_source, target=spec.no_path_target),
                tables,
            )
        )
    elif vector == "no_path_denied":
        baseline = _record("baseline", host, by_name("discovered"), tables)
        present = [_grant_present(host, grant) for grant in _DENIED_GRANTS]
        for operation, definition, action in _DENIED_GRANTS:
            host.authority.revoke_permission(
                wiring.SUBJECT,
                mapping.TENANT,
                operation,
                definition,
                action,
                mapping.SCOPE,
                actor="operator",
            )
        absent = [not _grant_present(host, grant) for grant in _DENIED_GRANTS]
        calls.extend(
            [
                baseline,
                _record("denied", host, by_name("discovered"), tables),
            ]
        )
        detail = {
            "grant_present_before": all(present),
            "grant_absent_after": all(absent),
            "revoked_grants": [list(grant) for grant in _DENIED_GRANTS],
        }
    elif vector == "discovery_depth_limit":
        calls.append(_record("baseline", host, by_name("discovered"), tables))
        event = None
        bound, bounded_reader = _constrained(
            host, discovery=LinkRouteDiscoveryLimits(1, 64, 100_000, 10.0, event)
        )
        calls.append(
            _record(
                "attempt",
                bound,
                lambda: bounded_reader.read(spec.source, target=spec.target),
                tables,
            )
        )
    elif vector == "execution_row_limit":
        calls.append(_record("baseline", host, by_name("explicit_loans"), tables))
        bound, bounded_reader = _constrained(
            host, limits=LinkTraversalLimits(4, 64, 1, 100_000, 10.0)
        )
        calls.append(
            _record(
                "attempt",
                bound,
                lambda: bounded_reader.read(spec.source, links=("loans", "book")),
                tables,
            )
        )
    elif vector == "discovery_cancel":
        calls.append(_record("baseline", host, by_name("discovered"), tables))
        event = threading.Event()
        event.set()
        bound, bounded_reader = _constrained(
            host,
            discovery=LinkRouteDiscoveryLimits(4, 64, 100_000, 10.0, event),
        )
        calls.append(
            _record(
                "attempt",
                bound,
                lambda: bounded_reader.read(spec.source, target=spec.target),
                tables,
            )
        )
    elif vector == "execution_cancel":
        calls.append(_record("baseline", host, by_name("explicit_loans"), tables))
        event = threading.Event()
        event.set()
        bound, bounded_reader = _constrained(
            host,
            limits=LinkTraversalLimits(4, 64, 16, 100_000, 10.0, event),
        )
        calls.append(
            _record(
                "attempt",
                bound,
                lambda: bounded_reader.read(spec.source, links=("loans", "book")),
                tables,
            )
        )
    else:
        raise ValueError("unknown library refusal vector")
    return {"vector": vector, "fixture": fixture.name, "calls": calls, **detail}


def _lab_vector(vector: str, root: Path) -> dict[str, object]:
    if vector == "unexported_link_phase":
        return {
            "vector": vector,
            "fixture": "static-link-phase",
            "raised": type(lab_inputs.unexported_link_error()).__name__,
        }
    if vector not in _LAB_VECTORS:
        raise ValueError("unknown lab refusal vector")
    fixture = root / vector
    host = _lab_host(fixture)
    reader = consumer.GovernedReadConsumer(host)
    alpha, beta = lab_inputs.LAB_ALPHA, lab_inputs.LAB_BETA
    calls: list[dict[str, object]] = []
    if vector == "lab_internal_non_ambiguity":
        calls.append(
            _record(
                "discovery",
                host,
                lambda: reader.read(alpha, target=beta),
                _LAB_TABLES,
                lambda: host.reader.read(alpha, target=beta),
            )
        )
    elif vector == "lab_internal_explicit_refused":
        calls.append(
            _record(
                "internal",
                host,
                lambda: reader.read(alpha, links=("alpha_internal",)),
                _LAB_TABLES,
            )
        )
    elif vector == "lab_cycle_explicit_refused":
        calls.append(
            _record(
                "cycle",
                host,
                lambda: reader.read(alpha, links=("alpha_to_beta", "beta_to_alpha")),
                _LAB_TABLES,
            )
        )
    elif vector == "lab_cycle_only_no_path":
        calls.append(
            _record("cycle_only", host, lambda: reader.read(beta, target=beta), _LAB_TABLES)
        )
    return {"vector": vector, "fixture": fixture.name, "calls": calls}


def probe(domain: str, layout: str, vectors: Sequence[str], root: Path) -> dict[str, object]:
    """Run the selected vectors in one isolated installed child."""
    if set(vectors) - set(VECTORS):
        raise ValueError("unknown refusal vector")
    if layout not in ("primary", "remapped"):
        raise ValueError("unknown layout")
    observations: list[dict[str, object]] = []
    for vector in vectors:
        if domain == "library" and vector in _LIBRARY_VECTORS:
            observations.append(_library_vector(vector, model.DOMAINS[domain], layout, root))
        elif vector in _LAB_VECTORS or vector == "unexported_link_phase":
            observations.append(_lab_vector(vector, root))
        else:
            raise ValueError("vector is not available for the selected domain")
    package = Path(cast(str, sys.modules["codology"].__file__)).resolve()
    app = Path(wiring.__file__).resolve()
    return {
        "domain": domain,
        "layout": layout,
        "vectors": list(vectors),
        "observations": observations,
        "origin": {
            "package_from_site_packages": "site-packages" in package.parts,
            "app_from_stage": _APP in app.parents,
        },
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", choices=(*model.DOMAINS, "lab"), required=True)
    parser.add_argument("--layout", choices=("primary", "remapped"), required=True)
    parser.add_argument("--vector", choices=("all", *VECTORS), default="all")
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    arguments = parser.parse_args()
    selected = list(VECTORS) if arguments.vector == "all" else [arguments.vector]
    report = probe(arguments.domain, arguments.layout, selected, arguments.root)
    arguments.report.parent.mkdir(parents=True, exist_ok=True)
    arguments.report.write_text(
        json.dumps(report, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
