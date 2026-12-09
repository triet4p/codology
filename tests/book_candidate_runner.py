"""Exact-Book observations from one installed candidate child process.

This support module runs only inside a child of the non-editable candidate,
staged beside the byte-pinned application it drives. Each invocation is one
fresh process: host sessions are opened anew in that process and no cursor,
ref or session token is carried between invocations. The report carries only
logical keys, projected values, revisions, counts and refusal booleans — no
cursor or ref bytes, physical names, paths or credentials. The parent owns
every expectation and observes the SQLite files itself.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Protocol, cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

import codology  # noqa: E402
from codology.adapters.sqlite.provider import SQLiteProvider  # noqa: E402
from codology.adapters.sqlite.typed_provider import (  # noqa: E402
    ObjectMaterializer,
    ObjectReadGate,
    inspect_unique_key,
)
from codology.adapters.value_codec import ValueCodec  # noqa: E402
from codology.host.authority.keys import HostKeyRegistry, HostKeyRegistryError  # noqa: E402
from codology.host.authority.login import LoginIdentity  # noqa: E402
from codology.host.authority.principal import PrincipalBoundary  # noqa: E402
from codology.host.authority.session import HostSession, SessionGrantSet  # noqa: E402
from codology.model.value_types import LogicalType  # noqa: E402
from codology.read.query import (  # noqa: E402
    OrderBy,
    Principal,
    QueryRow,
    ReadGrant,
    SecureQueryProvider,
    VersionedRef,
)
from codology.read.schema import (  # noqa: E402
    FieldGrant,
    FieldSpec,
    LogicalSchema,
    ProjectionRefused,
    ReadRequest,
    project_row,
)
from codology.read.typed_object import KeyEntry, ObjectMaterializationError, TypedPage  # noqa: E402
from conformance.fieldmap import FieldMap, FieldMappedProvider  # noqa: E402
from examples.governed_read import model, wiring  # noqa: E402
from examples.governed_read.book_creation import normalize_book_creation  # noqa: E402
from examples.governed_read.book_creation_admission import (  # noqa: E402
    BookCreationAdmissionRefused,
    admit_book_creation,
)
from examples.governed_read.book_creation_write import (  # noqa: E402
    BookCreationRefused,
    create_book,
)
from examples.governed_read.book_mapping import (  # noqa: E402
    FIELD_REMAPPED_BOOK_LAYOUT,
    STANDARD_BOOK_LAYOUT,
    BookLayout,
    book_binding,
    build_book_database,
)
from examples.governed_read.mapping import SCOPE, TENANT  # noqa: E402
from examples.governed_read.model import BOOK, SESSION, Book  # noqa: E402

CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
OTHER_SCOPE = "scope-other"
OTHER_TENANT = "tenant-other"
READER = "guide-reader"
READ_PERMISSION = f"{BOOK.identity}.read"
REFUSAL = "book creation was refused."
CREATED_KEY = "B-9"
CREATED_LABEL = "manual"
OVERRIDE_KEY = "B-OVR"
OVERRIDE_LABEL = "explicit"
OVERRIDE_RANK = 7
NEIGHBORS = (("B-1", "a-neighbor", 5), ("B-3", "z-neighbor", 6))
CANARIES = (
    ("B-outside", TENANT, OTHER_SCOPE, "outside", 3, 5),
    ("B-other-tenant", OTHER_TENANT, SCOPE, "canary", 9, 1),
)

STANDARD_PHYSICAL = {
    "table": "library_books",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "label": "label",
    "rank": "rank",
    "revision": "version",
}
REMAPPED_PHYSICAL = {
    "table": "library_book_record_v2",
    "key": "book_key",
    "tenant": "tenant_ref",
    "scope": "scope_ref",
    "label": "label",
    "rank": "rank_value",
    "revision": "revision_no",
}

_BOOK_SCHEMA = LogicalSchema(
    BOOK,
    Book,
    {
        "label": FieldSpec(lambda value: type(value) is str),
        "rank": FieldSpec(lambda value: type(value) is int),
    },
)


class _ResolvingProvider(Protocol):
    def resolve(self, ref: VersionedRef[object], grant: ReadGrant) -> QueryRow[object] | None: ...


def _layout(name: str) -> tuple[BookLayout, dict[str, str]]:
    if name == "standard":
        return STANDARD_BOOK_LAYOUT, STANDARD_PHYSICAL
    return FIELD_REMAPPED_BOOK_LAYOUT, REMAPPED_PHYSICAL


def _database(root: Path) -> Path:
    return root / "books.sqlite3"


def _provision_creator(host: wiring.ExampleHost) -> tuple[HostSession, SessionGrantSet]:
    host.authority.create_account(
        CREATOR,
        "guide-creator@example.test",
        actor="operator",
        credential_hash="local-test-hash",
    )
    host.authority.add_membership(CREATOR, TENANT, actor="operator")
    host.authority.grant_permission(
        CREATOR, TENANT, "write", BOOK.identity, "create", SCOPE, actor="operator"
    )
    ticket = host.registry.open(
        LoginIdentity(CREATOR, 1), tenant=TENANT, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    return ticket, host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)


def _open_creator(root: Path) -> tuple[wiring.ExampleHost, HostSession, SessionGrantSet]:
    """Reopen the persisted authority and open a session new to this process."""
    host = wiring.build(root / "authority", model.LIBRARY, create=False)
    ticket = host.registry.open(
        LoginIdentity(CREATOR, 1), tenant=TENANT, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
    return host, ticket, grants


def _seed(
    database: Path, physical: dict[str, str], registry: HostKeyRegistry, *, neighbors: bool
) -> None:
    rows: list[tuple[object, ...]] = list(CANARIES)
    if neighbors:
        rows = [(key, TENANT, SCOPE, label, rank, 1) for key, label, rank in NEIGHBORS] + rows
    with closing(sqlite3.connect(database)) as connection:
        connection.executemany(
            f'INSERT INTO "{physical["table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        connection.commit()
    if neighbors:
        for key, _, _ in NEIGHBORS:
            registry.issue(KeyEntry(BOOK, TENANT, key))


class _ReadWorld:
    def __init__(self, root: Path, layout: BookLayout, physical: dict[str, str]) -> None:
        self.database = _database(root)
        self.layout = layout
        self.physical = physical
        creation_provider = SQLiteProvider(self.database, SESSION, (book_binding(layout),))
        self.registry = HostKeyRegistry(creation_provider, (BOOK,))
        if layout is STANDARD_BOOK_LAYOUT:
            self.read_provider: SecureQueryProvider = SQLiteProvider(
                self.database, SESSION, (book_binding(layout),)
            )
        else:
            self.read_provider = FieldMappedProvider(
                database=self.database,
                session=SESSION,
                maps=(
                    FieldMap(
                        identity=BOOK.identity,
                        definition_version=BOOK.version,
                        table=physical["table"],
                        fields={
                            "id": physical["key"],
                            "version": physical["revision"],
                            "tenant": physical["tenant"],
                            "scope": physical["scope"],
                            "label": physical["label"],
                            "rank": physical["rank"],
                        },
                        value_types={
                            "id": str,
                            "version": int,
                            "tenant": str,
                            "scope": str,
                            "label": str,
                            "rank": int,
                        },
                    ),
                ),
            )
        proof = inspect_unique_key(
            self.database,
            BOOK,
            table=physical["table"],
            tenant_column=physical["tenant"],
            key_column=physical["key"],
        )
        codec = ValueCodec.bind(
            _BOOK_SCHEMA,
            types={"label": LogicalType.TEXT, "rank": LogicalType.INTEGER},
            columns={"label": physical["label"], "rank": physical["rank"]},
            table=physical["table"],
            passthrough=("id", "version", "tenant", "scope"),
        )
        full_authority = FieldGrant(BOOK, frozenset({"label", "rank"}))
        self.materializer = ObjectMaterializer(
            (codec,), self.registry, authority=full_authority, proofs=(proof,)
        )
        restricted = ObjectMaterializer(
            (codec,),
            self.registry,
            authority=FieldGrant(BOOK, frozenset({"label"})),
            proofs=(proof,),
        )
        self.reader = Principal(READER, TENANT, frozenset({READ_PERMISSION}))
        self.grant = ReadGrant(READER, BOOK, TENANT, (SCOPE,), READ_PERMISSION)
        self.gate = ObjectReadGate(self.materializer)
        self.restricted_gate = ObjectReadGate(restricted)

    def read(
        self,
        *,
        selected: tuple[str, ...] = ("label", "rank"),
        limit: int = 10,
        cursor: str | None = None,
        restricted: bool = False,
    ) -> TypedPage[object]:
        gate = self.restricted_gate if restricted else self.gate
        return gate.objects(
            provider=self.read_provider,
            principal=self.reader,
            grant=self.grant,
            schema=_BOOK_SCHEMA,
            request=ReadRequest(selected),
            order=OrderBy("label"),
            cursor=cursor,
            limit=limit,
            count_requested=True,
        )

    def resolve(self, ref: VersionedRef[object]) -> dict[str, object]:
        provider = cast(_ResolvingProvider, self.read_provider)
        row = provider.resolve(ref, self.grant)
        if row is None:
            return {"resolved": False, "reason": "no_row"}
        projection = project_row(
            _BOOK_SCHEMA,
            row,
            ReadRequest(("label", "rank")),
            FieldGrant(BOOK, frozenset({"label", "rank"})),
        )
        try:
            resolved = self.materializer.from_projection(projection, ref, tenant=TENANT)
        except ObjectMaterializationError:
            return {"resolved": False, "reason": "lifecycle_refused"}
        return {
            "resolved": True,
            "key": resolved.key,
            "revision": resolved.revision,
            "values": dict(resolved.values),
        }


def _page_view(page: TypedPage[object]) -> dict[str, object]:
    return {
        "keys": [item.key for item in page.objects],
        "revisions": [item.revision for item in page.objects],
        "values": [dict(item.values) for item in page.objects],
        "count": page.count,
        "has_cursor": page.next_cursor is not None,
    }


def _create(
    host: wiring.ExampleHost,
    ticket: HostSession,
    grants: SessionGrantSet,
    root: Path,
    layout: BookLayout,
    *,
    key: str,
    values: dict[str, object],
) -> KeyEntry:
    admission = admit_book_creation(
        boundary=PrincipalBoundary(host.policy),
        ticket=ticket,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=grants,
        values=normalize_book_creation(values),
        tenant=TENANT,
        scope=SCOPE,
    )
    database = _database(root)
    provider = SQLiteProvider(database, SESSION, (book_binding(layout),))
    registry = HostKeyRegistry(provider, (BOOK,))
    return create_book(
        admission=admission, key=key, provider=provider, registry=registry, layout=layout
    )


def _setup_world(
    root: Path, layout: BookLayout, physical: dict[str, str], *, neighbors: bool
) -> tuple[wiring.ExampleHost, HostSession, SessionGrantSet, HostKeyRegistry]:
    host = wiring.build(root / "authority", model.LIBRARY)
    ticket, grants = _provision_creator(host)
    database = build_book_database(_database(root), layout)
    provider = SQLiteProvider(database, SESSION, (book_binding(layout),))
    registry = HostKeyRegistry(provider, (BOOK,))
    _seed(database, physical, registry, neighbors=neighbors)
    return host, ticket, grants, registry


def _admitted(
    host: wiring.ExampleHost,
    ticket: HostSession,
    grants: SessionGrantSet,
    *,
    tenant: str,
    scope: str,
) -> bool:
    """True when admission refuses uniformly; False when it wrongly admits."""
    try:
        admit_book_creation(
            boundary=PrincipalBoundary(host.policy),
            ticket=ticket,
            child=CREATOR_CHILD,
            channel=CREATOR_CHANNEL,
            grants=grants,
            values=normalize_book_creation({"label": CREATED_LABEL}),
            tenant=tenant,
            scope=scope,
        )
    except BookCreationAdmissionRefused as exc:
        return str(exc) == REFUSAL and CREATED_KEY not in str(exc)
    return False


def probe() -> dict[str, object]:
    before = set(sys.modules)
    from examples.governed_read import (
        book_creation_write,
        consumer,
        mapping,
    )
    from examples.governed_read import (
        wiring as staged_wiring,
    )

    origin = Path(codology.__file__).resolve()
    environment = Path(sys.prefix).resolve()
    site_dirs = [Path(item).resolve() for item in sys.path if "site-packages" in item]
    inventory = sorted(
        (item.metadata["Name"].lower().replace("_", "-"), item.version)
        for item in importlib.metadata.distributions()
    )

    def under_app(module: object) -> bool:
        source = getattr(module, "__file__", None)
        if source:
            return Path(str(source)).resolve().is_relative_to(_APP)
        paths = list(getattr(module, "__path__", []))
        return bool(paths) and all(Path(item).resolve().is_relative_to(_APP) for item in paths)

    staged = (consumer, mapping, staged_wiring, book_creation_write)
    leaked = sorted(
        name
        for name in set(sys.modules) - before
        if name.split(".")[0] in ("examples", "conformance", "tests")
        and not under_app(sys.modules[name])
    )
    write_source = Path(book_creation_write.__file__).resolve()
    return {
        "installed_from_site_packages": any(
            origin.is_relative_to(site) and site.is_relative_to(environment) for site in site_dirs
        ),
        "inventory": [[name, version] for name, version in inventory],
        "app_modules_from_stage": all(under_app(module) for module in staged),
        "book_write_sha256": "sha256:" + hashlib.sha256(write_source.read_bytes()).hexdigest(),
        "checkout_leaks": leaked,
    }


def run(vector: str, phase: str, layout_name: str, root: Path) -> dict[str, object]:
    layout, physical = _layout(layout_name)
    if vector == "probe":
        return probe()
    if phase == "setup":
        host, ticket, grants, _registry = _setup_world(
            root, layout, physical, neighbors=vector in ("default", "lifecycle")
        )
        report: dict[str, object] = {"setup": True}
        if vector == "default" or vector == "lifecycle":
            entry = _create(
                host, ticket, grants, root, layout, key=CREATED_KEY, values={"label": CREATED_LABEL}
            )
            report["created_key"] = entry.key
        elif vector == "override":
            entry = _create(
                host,
                ticket,
                grants,
                root,
                layout,
                key=OVERRIDE_KEY,
                values={"label": OVERRIDE_LABEL, "rank": OVERRIDE_RANK},
            )
            report["created_key"] = entry.key
        elif vector == "rollback":
            with closing(sqlite3.connect(_database(root))) as connection:
                connection.execute(
                    "CREATE TRIGGER book_create_sabotage BEFORE INSERT "
                    "ON codology_host_key_registry "
                    "BEGIN SELECT RAISE(ABORT, 'fixture sabotage') WHERE EXISTS "
                    f'(SELECT 1 FROM "{physical["table"]}" '
                    f'WHERE "{physical["tenant"]}" = NEW.tenant '
                    f'AND "{physical["key"]}" = NEW.canonical_key); END'
                )
                connection.commit()
            report["trigger_installed"] = True
        return report
    if phase == "readback":
        _host, _ticket, _grants = _open_creator(root)
        world = _ReadWorld(root, layout, physical)
        return {
            "fresh_session": True,
            "page": _page_view(world.read(limit=10)),
            "created_permits": world.registry.permits(BOOK, TENANT, CREATED_KEY),
            "override_permits": world.registry.permits(BOOK, TENANT, OVERRIDE_KEY),
        }
    if vector == "denial" and phase == "attempt":
        host = wiring.build(root / "authority", model.LIBRARY, create=False)
        reader_refused = _reader_refused(host)
        ticket = host.registry.open(
            LoginIdentity(CREATOR, 1),
            tenant=TENANT,
            child=CREATOR_CHILD,
            channel=CREATOR_CHANNEL,
        )
        grants = host.registry.authorize(ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL)
        return {
            "reader_refused": reader_refused,
            "wrong_scope_refused": _admitted(
                host, ticket, grants, tenant=TENANT, scope=OTHER_SCOPE
            ),
            "wrong_tenant_refused": _admitted(
                host, ticket, grants, tenant=OTHER_TENANT, scope=SCOPE
            ),
        }
    if vector == "rollback" and phase == "attempt":
        host, ticket, grants = _open_creator(root)
        admission = admit_book_creation(
            boundary=PrincipalBoundary(host.policy),
            ticket=ticket,
            child=CREATOR_CHILD,
            channel=CREATOR_CHANNEL,
            grants=grants,
            values=normalize_book_creation({"label": CREATED_LABEL}),
            tenant=TENANT,
            scope=SCOPE,
        )
        database = _database(root)
        provider = SQLiteProvider(database, SESSION, (book_binding(layout),))
        registry = HostKeyRegistry(provider, (BOOK,))
        refused = False
        uniform = False
        try:
            create_book(
                admission=admission,
                key=CREATED_KEY,
                provider=provider,
                registry=registry,
                layout=layout,
            )
        except BookCreationRefused as exc:
            refused = True
            uniform = str(exc) == REFUSAL and CREATED_KEY not in str(exc)
        return {"admitted": True, "refused": refused, "uniform": uniform}
    if vector == "lifecycle" and phase == "retire":
        _host, _ticket, _grants = _open_creator(root)
        world = _ReadWorld(root, layout, physical)
        full = world.read(limit=10)
        issued = {item.key: item.ref for item in full.objects}
        first = world.read(limit=1)
        restricted_refused = False
        try:
            world.read(limit=10, restricted=True)
        except ProjectionRefused:
            restricted_refused = True
        entry = KeyEntry(BOOK, TENANT, CREATED_KEY)
        stale_refused = False
        try:
            world.registry.retire(entry, expected_revision=2)
        except HostKeyRegistryError:
            stale_refused = True
        still_permits = world.registry.permits(BOOK, TENANT, CREATED_KEY)
        world.registry.retire(entry, expected_revision=1)
        continuation = world.read(limit=10, cursor=first.next_cursor)
        fresh = world.read(limit=10)
        return {
            "fresh_session": True,
            "full_page": _page_view(full),
            "first_page": _page_view(first),
            "restricted_refused": restricted_refused,
            "stale_retire_refused": stale_refused,
            "still_permits_after_stale": still_permits,
            "continuation_page": _page_view(continuation),
            "fresh_page": _page_view(fresh),
            "retired_resolve": world.resolve(issued[CREATED_KEY]),
            "neighbor_resolves": [world.resolve(issued[key]) for key, _, _ in NEIGHBORS],
        }
    if vector == "lifecycle" and phase == "fresh":
        _host, _ticket, _grants = _open_creator(root)
        world = _ReadWorld(root, layout, physical)
        return {"fresh_session": True, "page": _page_view(world.read(limit=10))}
    raise ValueError("unknown vector/phase")


def _reader_refused(host: wiring.ExampleHost) -> bool:
    """The wiring default session has read authority but no creation grant."""
    try:
        admit_book_creation(
            boundary=PrincipalBoundary(host.policy),
            ticket=host.session,
            child=wiring.CHILD,
            channel=wiring.CHANNEL,
            grants=host.grants,
            values=normalize_book_creation({"label": CREATED_LABEL}),
            tenant=TENANT,
            scope=SCOPE,
        )
    except BookCreationAdmissionRefused as exc:
        return str(exc) == REFUSAL
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", choices=("standard", "field-remapped"), required=True)
    parser.add_argument(
        "--vector",
        choices=("probe", "default", "override", "denial", "rollback", "lifecycle"),
        required=True,
    )
    parser.add_argument(
        "--phase", choices=("setup", "readback", "attempt", "retire", "fresh"), required=True
    )
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.vector, args.phase, args.layout, args.root)
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
