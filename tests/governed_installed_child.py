"""Installed-candidate child for governed read and creation lanes.

This support module runs only inside a child of the non-editable candidate,
staged beside byte-pinned copies of the example applications it drives. It
exercises the real host gates (governed traversal, queue Function set read,
Member creation and Reservation creation) and reports every outcome as data,
including refusals with their error class names. The parent judges the
results against an independent read-only oracle over the same files; no
expected value is taken from the APIs under test.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

import codology  # noqa: E402
from codology.adapters.sqlite.provider import SQLiteProvider  # noqa: E402
from codology.host.authority.keys import HostKeyRegistry  # noqa: E402
from codology.host.authority.login import LoginIdentity  # noqa: E402
from codology.host.authority.principal import PrincipalBoundary  # noqa: E402
from codology.host.authority.session import HostSession, SessionGrantSet  # noqa: E402
from codology.read.typed_object import KeyEntry  # noqa: E402
from conformance.links import prove_link_mapping  # noqa: E402
from examples.governed_read import mapping, model, wiring  # noqa: E402
from examples.governed_read.consumer import GovernedReadConsumer  # noqa: E402
from examples.governed_read.mapping import TENANT as GOVERNED_TENANT  # noqa: E402
from examples.governed_read.member_creation import normalize_member_creation  # noqa: E402
from examples.governed_read.member_creation_admission import (  # noqa: E402
    admit_member_creation,
)
from examples.governed_read.member_creation_write import (  # noqa: E402
    create_member,
)
from examples.governed_read.member_mapping import (  # noqa: E402
    FIELD_REMAPPED_MEMBER_LAYOUT,
    STANDARD_MEMBER_LAYOUT,
    MemberLayout,
    build_member_database,
    member_binding,
)
from examples.governed_read.reservation_creation import normalize_reservation_creation  # noqa: E402
from examples.governed_read.reservation_creation_admission import (  # noqa: E402
    admit_reservation_creation,
)
from examples.governed_read.reservation_creation_write import (  # noqa: E402
    create_reservation,
)
from examples.governed_read.reservation_link_mapping import (  # noqa: E402
    REMAPPED_RESERVATION_LINK_LAYOUT,
    STANDARD_RESERVATION_LINK_LAYOUT,
    ReservationLinkLayout,
    prove_reservation_link_write_binding,
)
from examples.governed_read.reservation_mapping import (  # noqa: E402
    REMAPPED_RESERVATION_LAYOUT,
    STANDARD_RESERVATION_LAYOUT,
    ReservationLayout,
)
from examples.library_queue_traversal import declarations as queue_decl  # noqa: E402
from examples.library_queue_traversal.wiring import CombinedFixture, combined_fixture  # noqa: E402

MEMBER = model.MEMBER
BOOK = model.BOOK
RESERVATION = model.RESERVATION
SESSION = model.SESSION
SCOPE = "scope-guide"
OTHER_SCOPE = "scope-other"
CREATOR = "guide-creator"
CREATOR_CHILD = "creator-child"
CREATOR_CHANNEL = "creator-channel"


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _origin() -> dict[str, object]:
    origin = Path(codology.__file__).resolve()
    environment = Path(sys.prefix).resolve()
    site_dirs = [Path(item).resolve() for item in sys.path if "site-packages" in item]
    inventory = sorted(
        (item.metadata["Name"].lower().replace("_", "-"), item.version)
        for item in importlib.metadata.distributions()
    )
    return {
        "origin_in_site_packages": any(
            origin.is_relative_to(site) and site.is_relative_to(environment) for site in site_dirs
        ),
        "inventory": [list(pair) for pair in inventory],
        "python": sys.version.split()[0],
    }


def _attempt(fn: object) -> dict[str, object]:
    """Run one gated operation and report its outcome as data."""
    try:
        value = fn()  # type: ignore[operator]
    except Exception as exc:  # noqa: BLE001 - refusal class is the observation
        return {"ok": False, "error": type(exc).__name__, "message": str(exc)}
    return {"ok": True, "value": value}


def _view(value: object) -> object:
    if isinstance(value, dict):
        view = cast(dict[str, object], value)
        return {"ok": view["ok"], "error": view.get("error")}
    return value


def _ro_snapshot(database: Path, queries: tuple[str, ...]) -> list[list[list[object]]]:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        connection.execute("PRAGMA query_only = ON")
        return [[list(row) for row in connection.execute(q).fetchall()] for q in queries]


def _governed(root: Path, domain: str, layout: str) -> dict[str, object]:
    spec = model.LIBRARY if domain == "library" else model.PROCUREMENT_FINANCE
    host = wiring.build(root, spec, layout=layout)
    consumer = GovernedReadConsumer(host)
    report = consumer.run_flow()
    first = consumer.read(spec.source, links=spec.links, limit=1, count=True)
    second = consumer.read(
        spec.source, links=spec.links, limit=1, count=True, cursor=first.next_cursor
    )

    other = "remapped" if layout == "primary" else "primary"
    before_hash = _sha256(host.database)
    cross = _attempt(
        lambda: prove_link_mapping(
            spec.declarations, mapping.bindings_for(spec, other), host.database
        )
    )
    proof = prove_link_mapping(spec.declarations, mapping.bindings_for(spec, layout), host.database)
    copy_path = root / "copy.sqlite3"
    copy_path.write_bytes(host.database.read_bytes())
    edge = proof.graph.edges[0] if proof.graph.edges else None
    binds_own = (
        proof.binds(mapping_provider(host.database, spec, layout), edge)
        if edge is not None
        else None
    )
    binds_copy = (
        proof.binds(mapping_provider(copy_path, spec, layout), edge) if edge is not None else None
    )
    return {
        "database_name": host.database.name,
        "explicit_keys": [row.key for row in report.explicit.rows],
        "explicit_count": report.explicit.count,
        "explicit_first_fields": dict(report.explicit.rows[0].fields),
        "discovered_keys": [row.key for row in report.discovered.rows],
        "discovered_count": report.discovered.count,
        "resolved_key": report.resolved.key,
        "resolved_fields": dict(report.resolved.fields),
        "ambiguity": {
            key: (list(cast("tuple[object, ...]", value)) if isinstance(value, tuple) else value)
            for key, value in dict(report.ambiguity).items()
        },
        "no_path": dict(report.no_path),
        "function": (
            {"function": report.function.function, "result": report.function.result}
            if report.function is not None
            else None
        ),
        "pages": [
            {
                "keys": [row.key for row in page.rows],
                "count": page.count,
                "has_cursor": page.next_cursor is not None,
            }
            for page in (first, second)
        ],
        "cross_layout_error": cross.get("error"),
        "binds_own": binds_own,
        "binds_copy": binds_copy,
        "database_unchanged_by_proof_refusals": _sha256(host.database) == before_hash,
    }


def mapping_provider(database: Path, spec: model.DomainSpec, layout: str) -> SQLiteProvider:
    return SQLiteProvider(database, SESSION, mapping.bindings_for(spec, layout))


def _queue_walk(fixture: CombinedFixture, cursor: str = "") -> dict[str, object]:
    keys: list[list[str]] = []
    counts: list[int | None] = []
    pages: list[list[str]] = []
    while True:
        page = fixture.invoke(cursor)
        page_keys = [[row.definition.identity, row.key] for row in page.rows]
        pages.append([f"{identity}={key}" for identity, key in page_keys])
        keys.extend(page_keys)
        counts.append(page.count)
        if page.next_cursor is None:
            return {"keys": keys, "counts": counts, "pages": pages}
        cursor = page.next_cursor


def _queue(root: Path, layout: str) -> dict[str, object]:
    result: dict[str, object] = {"layout": layout}
    with combined_fixture(root / "main", layout) as fixture:
        result["database_name"] = fixture.database.name
        book_page = fixture.reader.read(queue_decl.MEMBER, links=("book_reservations",), count=True)
        loan_page = fixture.reader.read(
            queue_decl.MEMBER, links=("interlibrary_loans",), count=True
        )
        result["traversal_book"] = {
            "keys": [row.key for row in book_page.rows],
            "count": book_page.count,
        }
        result["traversal_loan"] = {
            "keys": [row.key for row in loan_page.rows],
            "count": loan_page.count,
        }
        result["queue"] = _queue_walk(fixture)
        fixture.retire(queue_decl.BR, "BR-2")
        book_after = fixture.reader.read(
            queue_decl.MEMBER, links=("book_reservations",), count=True
        )
        result["after_retire"] = {
            "traversal_book_keys": [row.key for row in book_after.rows],
            "traversal_book_count": book_after.count,
            "queue": _queue_walk(fixture),
        }
    if layout == "primary":
        _queue_continuation_and_revokes(root, result)
    return result


def _queue_continuation_and_revokes(root: Path, result: dict[str, object]) -> None:
    with combined_fixture(root / "continuation", "primary") as fixture:
        first = fixture.invoke("")
        result["continuation_first"] = {
            "keys": [[row.definition.identity, row.key] for row in first.rows],
            "count": first.count,
        }
        fixture.retire(queue_decl.ILL, "ILL-2")
        second = fixture.invoke(first.next_cursor or "")
        result["continuation_second"] = {
            "keys": [[row.definition.identity, row.key] for row in second.rows],
            "count": second.count,
            "has_cursor": second.next_cursor is not None,
        }
        result["continuation_database"] = fixture.database.name
    with combined_fixture(root / "revoke-member", "primary") as fixture:
        principal = fixture.principal()
        calls_before = fixture.provider_calls
        hash_before = _sha256(fixture.database)
        fixture.revoke("query", queue_decl.ILL.identity, "read")
        denied = _attempt(lambda: fixture.invoke(principal=principal))
        traversal = _attempt(
            lambda: fixture.reader.read(queue_decl.MEMBER, links=("interlibrary_loans",))
        )
        result["revoke_member"] = {
            "invoke_error": denied.get("error"),
            "provider_delta": fixture.provider_calls - calls_before,
            "database_unchanged": _sha256(fixture.database) == hash_before,
            "traversal_error": traversal.get("error"),
            "database_name": fixture.database.name,
        }
    with combined_fixture(root / "revoke-edge", "primary") as fixture:
        fixture.revoke("edge", queue_decl.MEMBER.identity, "interlibrary_loans")
        traversal = _attempt(
            lambda: fixture.reader.read(queue_decl.MEMBER, links=("interlibrary_loans",))
        )
        result["revoke_edge"] = {
            "traversal_error": traversal.get("error"),
            "queue": _queue_walk(fixture),
            "database_name": fixture.database.name,
        }


_MEMBER_PHYSICAL: dict[str, dict[str, str]] = {
    "primary": {
        "table": "lib_members",
        "key": "id",
        "tenant": "tenant",
        "scope": "scope",
        "label": "label",
        "revision": "version",
    },
    "remapped": {
        "table": "member_record_v2",
        "key": "id",
        "tenant": "tenant",
        "scope": "scope",
        "label": "label",
        "revision": "version",
    },
}


def _member_world(root: Path, layout_name: str) -> dict[str, object]:
    layout: MemberLayout = (
        STANDARD_MEMBER_LAYOUT if layout_name == "primary" else FIELD_REMAPPED_MEMBER_LAYOUT
    )
    host = wiring.build(root / "authority", model.LIBRARY)
    host.authority.create_account(
        CREATOR, "guide-creator@example.test", actor="operator", credential_hash="local-test-hash"
    )
    host.authority.add_membership(CREATOR, GOVERNED_TENANT, actor="operator")
    host.authority.grant_permission(
        CREATOR, GOVERNED_TENANT, "write", MEMBER.identity, "create", SCOPE, actor="operator"
    )
    ticket = host.registry.open(
        LoginIdentity(CREATOR, 1),
        tenant=GOVERNED_TENANT,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
    )
    grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
    physical = _MEMBER_PHYSICAL[layout_name]
    database = build_member_database(root / "members.sqlite3", layout)
    from codology.adapters.sqlite.provider import SQLiteProvider

    provider = SQLiteProvider(database, SESSION, (member_binding(layout),))
    registry = HostKeyRegistry(provider, (MEMBER,))
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["revision"]}") VALUES (?, ?, ?, ?, ?)',
            ("M-canary", "tenant-other", SCOPE, "canary", 1),
        )
        connection.execute(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["revision"]}") VALUES (?, ?, ?, ?, ?)',
            ("M-outside", GOVERNED_TENANT, OTHER_SCOPE, "outside", 5),
        )
        connection.execute(
            "INSERT INTO codology_host_key_registry "
            "(definition_identity, tenant, canonical_key, state) VALUES (?, ?, ?, 'active')",
            (BOOK.identity, GOVERNED_TENANT, "M-9"),
        )
        connection.commit()
    return {
        "host": host,
        "ticket": ticket,
        "grants": grants,
        "layout": layout,
        "database": database,
        "provider": provider,
        "registry": registry,
        "physical": physical,
    }


def _host(world: dict[str, object]) -> wiring.ExampleHost:
    return cast(wiring.ExampleHost, world["host"])


def _ticket(world: dict[str, object]) -> HostSession:
    return cast(HostSession, world["ticket"])


def _grants(world: dict[str, object]) -> SessionGrantSet:
    return cast(SessionGrantSet, world["grants"])


def _provider(world: dict[str, object]) -> SQLiteProvider:
    return cast(SQLiteProvider, world["provider"])


def _registry(world: dict[str, object]) -> HostKeyRegistry:
    return cast(HostKeyRegistry, world["registry"])


def _member_snapshot(world: dict[str, object]) -> list[list[list[object]]]:
    p = cast(dict[str, str], world["physical"])
    return _ro_snapshot(
        cast(Path, world["database"]),
        (
            f'SELECT "{p["tenant"]}", "{p["key"]}", "{p["scope"]}", "{p["label"]}", '
            f'"{p["revision"]}" FROM "{p["table"]}" ORDER BY "{p["tenant"]}", "{p["key"]}"',
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry ORDER BY definition_identity, tenant, canonical_key",
        ),
    )


def _member_admit(world: dict[str, object], values: dict[str, object]) -> object:
    return admit_member_creation(
        boundary=PrincipalBoundary(_host(world).policy),
        ticket=_ticket(world),
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=_grants(world),
        values=normalize_member_creation(values),
        tenant=GOVERNED_TENANT,
        scope=SCOPE,
    )


def _member_create(
    world: dict[str, object], key: str, values: dict[str, object]
) -> dict[str, object]:
    return _attempt(
        lambda: create_member(
            admission=_member_admit(world, values),
            key=key,
            provider=_provider(world),
            registry=_registry(world),
            layout=cast(MemberLayout, world["layout"]),
        )
    )


def _member(root: Path, layout_name: str) -> dict[str, object]:
    world = _member_world(root, layout_name)
    registry = cast(HostKeyRegistry, world["registry"])
    outcomes: dict[str, object] = {}
    outcomes["default"] = _member_create(world, "M-9", {})
    outcomes["explicit"] = _member_create(world, "M-10", {"label": "member-ten"})
    outcomes["null_label"] = _member_create(world, "M-11", {"label": None})
    before = _member_snapshot(world)
    outcomes["duplicate"] = _member_create(world, "M-9", {"label": "again"})
    outcomes["duplicate_unchanged"] = _member_snapshot(world) == before
    reader_ticket = _host(world).registry.open(
        LoginIdentity(wiring.SUBJECT, 1),
        tenant=GOVERNED_TENANT,
        child=wiring.CHILD,
        channel=wiring.CHANNEL,
    )
    reader_grants = _host(world).registry.authorize(
        reader_ticket, child=wiring.CHILD, channel=wiring.CHANNEL
    )
    outcomes["denied"] = _attempt(
        lambda: admit_member_creation(
            boundary=PrincipalBoundary(_host(world).policy),
            ticket=reader_ticket,
            child=wiring.CHILD,
            channel=wiring.CHANNEL,
            grants=reader_grants,
            values=normalize_member_creation({}),
            tenant=GOVERNED_TENANT,
            scope=SCOPE,
        )
    )
    outcomes["forged"] = _attempt(
        lambda: create_member(
            admission=object(),
            key="M-13",
            provider=_provider(world),
            registry=_registry(world),
            layout=cast(MemberLayout, world["layout"]),
        )
    )
    registry.retire(KeyEntry(MEMBER, GOVERNED_TENANT, "M-9"), 1)
    retired_snap = _member_snapshot(world)
    outcomes["retire_reissue"] = _member_create(world, "M-9", {"label": "again"})
    outcomes["retire_unchanged"] = _member_snapshot(world) == retired_snap
    outcomes["purge_seed"] = _member_create(world, "M-12", {})
    entry12 = KeyEntry(MEMBER, GOVERNED_TENANT, "M-12")
    registry.retire(entry12, 1)
    registry.purge(entry12)
    purged_snap = _member_snapshot(world)
    outcomes["purge_reissue"] = _member_create(world, "M-12", {"label": "again"})
    outcomes["purge_unchanged"] = _member_snapshot(world) == purged_snap
    p = cast(dict[str, str], world["physical"])
    database = cast(Path, world["database"])
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "CREATE TRIGGER member_create_sabotage BEFORE INSERT "
            "ON codology_host_key_registry "
            "BEGIN SELECT RAISE(ABORT, 'fixture sabotage') WHERE EXISTS "
            f'(SELECT 1 FROM "{p["table"]}" '
            f'WHERE "{p["tenant"]}" = NEW.tenant '
            f'AND "{p["key"]}" = NEW.canonical_key); END'
        )
        connection.commit()
    try:
        outcomes["rollback"] = _member_create(world, "M-13", {})
    finally:
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("DROP TRIGGER IF EXISTS member_create_sabotage")
            connection.commit()
    return {
        "layout": layout_name,
        "database_name": database.name,
        "outcomes": {key: _view(value) for key, value in outcomes.items()},
    }


_RESERVATION_PHYSICAL: dict[str, dict[str, str]] = {
    "primary": {
        "member_table": "lib_members",
        "book_table": "lib_books",
        "reservation_table": "lib_reservations",
        "key": "id",
        "tenant": "tenant",
        "scope": "scope",
        "label": "label",
        "revision": "version",
        "rank": "rank",
        "owner": "member_id",
        "title": "book_id",
    },
    "remapped": {
        "member_table": "member_record_v2",
        "book_table": "book_record_v2",
        "reservation_table": "reservation_record_v2",
        "key": "id",
        "tenant": "tenant",
        "scope": "scope",
        "label": "label",
        "revision": "version",
        "rank": "rank",
        "owner": "owner_ref",
        "title": "title_ref",
    },
}


def _reservation_world(root: Path, layout_name: str) -> dict[str, object]:
    layout: ReservationLayout = (
        STANDARD_RESERVATION_LAYOUT if layout_name == "primary" else REMAPPED_RESERVATION_LAYOUT
    )
    link_layout: ReservationLinkLayout = (
        STANDARD_RESERVATION_LINK_LAYOUT
        if layout_name == "primary"
        else REMAPPED_RESERVATION_LINK_LAYOUT
    )
    host = wiring.build(root, model.LIBRARY, layout=layout_name)
    creator = "guide-reservation-creator"
    host.authority.create_account(
        creator, "guide-reservation-creator@example.test", actor="operator", credential_hash="h"
    )
    host.authority.add_membership(creator, GOVERNED_TENANT, actor="operator")
    host.authority.grant_permission(
        creator, GOVERNED_TENANT, "write", RESERVATION.identity, "create", SCOPE, actor="operator"
    )
    ticket = host.registry.open(
        LoginIdentity(creator, 1),
        tenant=GOVERNED_TENANT,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
    )
    grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
    from codology.adapters.sqlite.provider import SQLiteProvider

    provider = SQLiteProvider(
        host.database, SESSION, mapping.bindings_for(model.LIBRARY, layout_name)
    )
    registry = HostKeyRegistry(provider, model.LIBRARY.definitions)
    return {
        "host": host,
        "provider": provider,
        "registry": registry,
        "layout": layout,
        "link_layout": link_layout,
        "layout_name": layout_name,
        "ticket": ticket,
        "grants": grants,
        "creator": creator,
        "physical": _RESERVATION_PHYSICAL[layout_name],
    }


def _reservation_snapshot(world: dict[str, object]) -> list[list[list[object]]]:
    p = cast(dict[str, str], world["physical"])
    host = _host(world)
    return _ro_snapshot(
        cast(Path, host.database),  # type: ignore[attr-defined]
        (
            f'SELECT "{p["tenant"]}", "{p["key"]}", "{p["scope"]}", "{p["label"]}", '
            f'"{p["revision"]}", "{p["owner"]}", "{p["title"]}" '
            f'FROM "{p["reservation_table"]}" ORDER BY "{p["tenant"]}", "{p["key"]}"',
            "SELECT definition_identity, tenant, canonical_key, state "
            "FROM codology_host_key_registry ORDER BY definition_identity, tenant, canonical_key",
            "PRAGMA foreign_key_check",
        ),
    )


def _reservation_proof(world: dict[str, object]) -> object:
    host = _host(world)
    return prove_reservation_link_write_binding(
        linked=model.LIBRARY.declarations,
        bindings=mapping.bindings_for(model.LIBRARY, cast(str, world["layout_name"])),
        database=host.database,  # type: ignore[attr-defined]
        provider=_provider(world),
        layout=world["link_layout"],  # type: ignore[arg-type]
    )


def _reservation_create(
    world: dict[str, object], key: str, values: dict[str, object]
) -> dict[str, object]:
    def run() -> object:
        admission = admit_reservation_creation(
            boundary=PrincipalBoundary(_host(world).policy),
            ticket=_ticket(world),
            child=CREATOR_CHILD,
            channel=CREATOR_CHANNEL,
            grants=_grants(world),
            values=normalize_reservation_creation(values),
            tenant=GOVERNED_TENANT,
            scope=SCOPE,
        )
        return create_reservation(
            admission=admission,
            key=key,
            provider=_provider(world),
            registry=_registry(world),
            layout=cast(ReservationLayout, world["layout"]),
            proof=_reservation_proof(world),
        )

    return _attempt(run)


def _reservation(root: Path, layout_name: str) -> dict[str, object]:
    world = _reservation_world(root, layout_name)
    host = _host(world)
    registry = cast(HostKeyRegistry, world["registry"])
    p = cast(dict[str, str], world["physical"])
    outcomes: dict[str, object] = {}
    with closing(sqlite3.connect(host.database)) as connection:  # type: ignore[attr-defined]
        connection.execute(
            f'INSERT INTO "{p["book_table"]}" '
            f'("{p["key"]}", "{p["tenant"]}", "{p["scope"]}", "{p["label"]}", '
            f'"{p["rank"]}", "{p["revision"]}") '
            "VALUES ('B-9', 'tenant-guide', 'scope-other', 'other-scope-book', 1, 1)"
        )
        connection.execute(
            f'INSERT INTO "{p["book_table"]}" ("{p["key"]}", "{p["tenant"]}", '
            f'"{p["scope"]}", "{p["label"]}", "{p["rank"]}", "{p["revision"]}") '
            "VALUES ('B-8', 'tenant-other', 'scope-guide', 'other-tenant-book', 1, 1)"
        )
        connection.commit()
    registry.issue(KeyEntry(BOOK, GOVERNED_TENANT, "B-9"))
    registry.issue(KeyEntry(BOOK, "tenant-other", "B-8"))
    outcomes["null_book"] = _reservation_create(world, "R-9", {"label": "nine", "member": "M-1"})
    outcomes["explicit_none"] = _reservation_create(
        world, "R-12", {"label": "twelve", "member": "M-1", "book": None}
    )
    outcomes["valid_book"] = _reservation_create(
        world, "R-10", {"label": "ten", "member": "M-2", "book": "B-1"}
    )
    outcomes["share_book"] = _reservation_create(
        world, "R-11", {"label": "eleven", "member": "M-1", "book": "B-1"}
    )
    before = _reservation_snapshot(world)
    outcomes["dangling_book"] = _reservation_create(
        world, "R-BAD1", {"label": "x", "member": "M-1", "book": "B-MISSING"}
    )
    outcomes["dangling_member"] = _reservation_create(
        world, "R-BAD2", {"label": "x", "member": "M-MISSING", "book": "B-1"}
    )
    outcomes["wrong_scope_book"] = _reservation_create(
        world, "R-BAD3", {"label": "x", "member": "M-1", "book": "B-9"}
    )
    outcomes["wrong_tenant_book"] = _reservation_create(
        world, "R-BAD4", {"label": "x", "member": "M-1", "book": "B-8"}
    )
    outcomes["duplicate"] = _reservation_create(world, "R-9", {"label": "again", "member": "M-2"})
    outcomes["negatives_unchanged"] = _reservation_snapshot(world) == before
    reader_ticket = host.registry.open(  # type: ignore[attr-defined]
        LoginIdentity(wiring.SUBJECT, 1),
        tenant=GOVERNED_TENANT,
        child=wiring.CHILD,
        channel=wiring.CHANNEL,
    )
    reader_grants = host.registry.authorize(
        reader_ticket, child=wiring.CHILD, channel=wiring.CHANNEL
    )
    outcomes["denied"] = _attempt(
        lambda: admit_reservation_creation(
            boundary=PrincipalBoundary(host.policy),  # type: ignore[arg-type]
            ticket=reader_ticket,
            child=wiring.CHILD,
            channel=wiring.CHANNEL,
            grants=reader_grants,
            values=normalize_reservation_creation({"label": "x", "member": "M-1"}),
            tenant=GOVERNED_TENANT,
            scope=SCOPE,
        )
    )
    proof = _reservation_proof(world)
    admission = admit_reservation_creation(
        boundary=PrincipalBoundary(host.policy),  # type: ignore[arg-type]
        ticket=_ticket(world),
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=_grants(world),
        values=normalize_reservation_creation({"label": "x", "member": "M-1"}),
        tenant=GOVERNED_TENANT,
        scope=SCOPE,
    )
    other_layout: ReservationLayout = (
        REMAPPED_RESERVATION_LAYOUT if layout_name == "primary" else STANDARD_RESERVATION_LAYOUT
    )
    outcomes["cross_layout_write"] = _attempt(
        lambda: create_reservation(
            admission=admission,
            key="R-BAD5",
            provider=_provider(world),
            registry=_registry(world),
            layout=other_layout,
            proof=proof,  # type: ignore[arg-type]
        )
    )
    outcomes["forged_admission"] = _attempt(
        lambda: create_reservation(
            admission=object(),
            key="R-BAD6",
            provider=_provider(world),
            registry=_registry(world),
            layout=cast(ReservationLayout, world["layout"]),
            proof=proof,  # type: ignore[arg-type]
        )
    )
    registry.retire(KeyEntry(BOOK, GOVERNED_TENANT, "B-2"), 1)
    outcomes["retired_book"] = _reservation_create(
        world, "R-BAD7", {"label": "x", "member": "M-1", "book": "B-2"}
    )
    with closing(sqlite3.connect(host.database)) as connection:  # type: ignore[attr-defined]
        connection.execute(
            "CREATE TRIGGER reservation_create_sabotage BEFORE INSERT "
            "ON codology_host_key_registry "
            "BEGIN SELECT RAISE(ABORT, 'fixture sabotage') WHERE EXISTS "
            f'(SELECT 1 FROM "{p["reservation_table"]}" '
            f'WHERE "{p["tenant"]}" = NEW.tenant '
            f'AND "{p["key"]}" = NEW.canonical_key); END'
        )
        connection.commit()
    try:
        outcomes["rollback"] = _reservation_create(
            world, "R-BAD8", {"label": "x", "member": "M-1", "book": "B-1"}
        )
    finally:
        with closing(sqlite3.connect(host.database)) as connection:  # type: ignore[attr-defined]
            connection.execute("DROP TRIGGER IF EXISTS reservation_create_sabotage")
            connection.commit()
    outcomes["final_row_count"] = len(_reservation_snapshot(world)[0])
    return {
        "layout": layout_name,
        "database_name": host.database.name,  # type: ignore[attr-defined]
        "outcomes": {key: _view(value) for key, value in outcomes.items()},
    }


def main() -> int:
    mode = sys.argv[1]
    root = Path(sys.argv[2])
    root.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {"mode": mode, "origin": _origin()}
    if mode == "governed":
        domain, layout = sys.argv[3], sys.argv[4]
        payload["result"] = _governed(root, domain, layout)
        payload["domain"], payload["layout"] = domain, layout
    elif mode == "queue":
        payload["result"] = _queue(root, sys.argv[3])
    elif mode == "member":
        payload["result"] = _member(root, sys.argv[3])
    elif mode == "reservation":
        payload["result"] = _reservation(root, sys.argv[3])
    else:
        raise SystemExit(f"unknown mode: {mode}")
    print("RESULT=" + json.dumps(payload, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
