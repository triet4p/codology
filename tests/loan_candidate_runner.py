"""Exact-Loan journey observations from one installed candidate child process.

This support module runs only inside a child of the non-editable candidate,
staged beside the byte-pinned application it drives. Each invocation is one
fresh process: host sessions are opened anew in that process and no cursor,
ref or session token is carried between invocations. The loan under test is
created through the real draft writer and lent through the real ``LendBook``
gate — never reseeded. The report carries only logical keys, projected
values, revisions, counts, codes and refusal booleans — no cursor or ref
bytes, physical names, paths or credentials. The parent owns every
expectation and observes the SQLite files itself.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

from key_lifecycle_support import lifecycle_registry  # noqa: E402

import codology  # noqa: E402
from codology.adapters.sqlite.guarded_sql import WriteStatement  # noqa: E402
from codology.adapters.sqlite.provider import SQLiteProvider  # noqa: E402
from codology.host.authority.keys import HostKeyRegistryError  # noqa: E402
from codology.host.authority.login import LoginIdentity  # noqa: E402
from codology.host.authority.principal import PrincipalBoundary  # noqa: E402
from codology.host.authority.session import HostSession, SessionGrantSet  # noqa: E402
from codology.model.snapshot import DefinitionKey  # noqa: E402
from codology.read.query import (  # noqa: E402
    ActiveSetUnavailable,
    OrderBy,
    QueryRequest,
    ReadGrant,
)
from codology.read.typed_object import KeyEntry  # noqa: E402
from examples.governed_read import model, wiring  # noqa: E402
from examples.governed_read.consumer import GovernedReadConsumer, RouteUnavailable  # noqa: E402
from examples.governed_read.loan_creation import normalize_loan_creation  # noqa: E402
from examples.governed_read.loan_creation_admission import (  # noqa: E402
    LoanCreationAdmissionRefused,
    admit_loan_creation,
)
from examples.governed_read.loan_creation_write import LoanCreationRefused, create_loan  # noqa: E402
from examples.governed_read.loan_lending import (  # noqa: E402
    LoanLendRefused,
    ensure_lend_tables,
    lend_loan_book,
)
from examples.governed_read.loan_link_mapping import (  # noqa: E402
    REMAPPED_LOAN_LINK_LAYOUT,
    STANDARD_LOAN_LINK_LAYOUT,
    LoanLinkLayout,
    LoanLinkWriteProof,
    prove_loan_link_write_binding,
)
from examples.governed_read.loan_mapping import (  # noqa: E402
    REMAPPED_LOAN_LAYOUT,
    STANDARD_LOAN_LAYOUT,
    LoanLayout,
)
from examples.governed_read.mapping import SCOPE, TENANT, bindings_for  # noqa: E402
from examples.governed_read.model import BOOK, LOAN, MEMBER  # noqa: E402

LIBRARIAN = "guide-librarian"
LIBRARIAN_CHILD = "guide-librarian-child"
LIBRARIAN_CHANNEL = "guide-librarian-channel"
CREATOR = "guide-creator"
CREATOR_CHILD = "guide-creator-child"
CREATOR_CHANNEL = "guide-creator-channel"
OTHER_SCOPE = "scope-other"
OTHER_TENANT = "tenant-other"
CANARY_TENANT = "tenant-canary"
REFUSAL = "loan creation was refused."
CREATED_LOAN = "L-9"
CREATED_BOOK = "B-3"

STANDARD_PHYSICAL = {
    "loan_table": "lib_loans",
    "book_table": "lib_books",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "status": "status",
    "revision": "version",
    "owner": "member_id",
    "title": "book_id",
}
REMAPPED_PHYSICAL = {
    "loan_table": "loan_record_v2",
    "book_table": "book_record_v2",
    "key": "id",
    "tenant": "tenant",
    "scope": "scope",
    "status": "status_value",
    "revision": "version",
    "owner": "owner_ref",
    "title": "title_ref",
}


@dataclass(frozen=True, slots=True)
class _World:
    host: wiring.ExampleHost
    raw: SQLiteProvider
    ticket: HostSession
    grants: SessionGrantSet
    creator_ticket: HostSession
    creator_grants: SessionGrantSet
    layout_name: str
    loan_layout: LoanLayout
    link_layout: LoanLinkLayout
    proof: LoanLinkWriteProof
    physical: dict[str, str]


def _layout(name: str) -> tuple[str, LoanLayout, LoanLinkLayout, dict[str, str]]:
    if name == "standard":
        return "primary", STANDARD_LOAN_LAYOUT, STANDARD_LOAN_LINK_LAYOUT, STANDARD_PHYSICAL
    return "remapped", REMAPPED_LOAN_LAYOUT, REMAPPED_LOAN_LINK_LAYOUT, REMAPPED_PHYSICAL


def _provision_accounts(host: wiring.ExampleHost) -> None:
    for subject in (LIBRARIAN, CREATOR):
        host.authority.create_account(
            subject, f"{subject}@example.test", actor="operator", credential_hash="local-test-hash"
        )
        host.authority.add_membership(subject, TENANT, actor="operator")
    for operation, definition, action in (
        ("invoke", model.LEND.identity, "lend"),
        ("query", MEMBER.identity, "read"),
        ("query", LOAN.identity, "read"),
        ("query", BOOK.identity, "read"),
        ("write", LOAN.identity, "status"),
        ("write", LOAN.identity, "book"),
    ):
        host.authority.grant_permission(
            LIBRARIAN, TENANT, operation, definition, action, SCOPE, actor="operator"
        )
    host.authority.grant_permission(
        CREATOR, TENANT, "write", LOAN.identity, "create", SCOPE, actor="operator"
    )


def _open_sessions(
    host: wiring.ExampleHost,
) -> tuple[HostSession, SessionGrantSet, HostSession, SessionGrantSet]:
    ticket = host.registry.open(
        LoginIdentity(LIBRARIAN, 1), tenant=TENANT, child=LIBRARIAN_CHILD, channel=LIBRARIAN_CHANNEL
    )
    grants = host.registry.authorize(ticket, child=LIBRARIAN_CHILD, channel=LIBRARIAN_CHANNEL)
    creator_ticket = host.registry.open(
        LoginIdentity(CREATOR, 1), tenant=TENANT, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    creator_grants = host.registry.authorize(
        creator_ticket, child=CREATOR_CHILD, channel=CREATOR_CHANNEL
    )
    return ticket, grants, creator_ticket, creator_grants


def _make_world(
    root: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
    *,
    create: bool,
) -> _World:
    host = wiring.build(root / "host", model.LIBRARY, layout=layout_name, create=create)
    ensure_lend_tables(host.database)
    if create:
        _provision_accounts(host)
    raw = SQLiteProvider(host.database, model.SESSION, bindings_for(model.LIBRARY, layout_name))
    ticket, grants, creator_ticket, creator_grants = _open_sessions(host)
    proof = prove_loan_link_write_binding(
        linked=model.LIBRARY.declarations,
        bindings=bindings_for(model.LIBRARY, layout_name),
        database=host.database,
        provider=raw,
        layout=link_layout,
    )
    return _World(
        host,
        raw,
        ticket,
        grants,
        creator_ticket,
        creator_grants,
        layout_name,
        loan_layout,
        link_layout,
        proof,
        physical,
    )


def _ref(world: _World, definition: DefinitionKey, key: str) -> object:
    grant = ReadGrant(LIBRARIAN, definition, TENANT, (SCOPE,), f"{definition.identity}.read")
    order_field = "rank" if definition == BOOK else "label"
    page = world.raw.fetch(
        QueryRequest(
            definition=definition,
            grant=grant,
            predicate=None,
            order=OrderBy(order_field),
            after=None,
            limit=50,
            count_requested=False,
            traverse=None,
            cursor_scope="",
            active=None,
        )
    )
    for row in page.rows:
        if row.key == key:
            return row.as_ref()
    raise AssertionError(f"no issued ref for {definition.identity} {key!r}")


def _admit(
    world: _World, *, member: str, tenant: str = TENANT, scope: str = SCOPE, label: str = "loan-new"
) -> object:
    return admit_loan_creation(
        boundary=PrincipalBoundary(world.host.policy),
        ticket=world.creator_ticket,
        child=CREATOR_CHILD,
        channel=CREATOR_CHANNEL,
        grants=world.creator_grants,
        values=normalize_loan_creation({"label": label, "member": member}),
        tenant=tenant,
        scope=scope,
    )


def _create_draft(world: _World, key: str = CREATED_LOAN, member: str = "M-2") -> None:
    create_loan(
        admission=_admit(world, member=member),
        key=key,
        provider=world.raw,
        registry=lifecycle_registry(world.host.key_registry),
        layout=world.loan_layout,
    )


def _lend(
    world: _World,
    loan_key: str,
    book_key: str,
    request_key: str,
    *,
    provider: SQLiteProvider | None = None,
) -> str:
    try:
        result = lend_loan_book(
            boundary=PrincipalBoundary(world.host.policy),
            ticket=world.ticket,
            child=LIBRARIAN_CHILD,
            channel=LIBRARIAN_CHANNEL,
            grants=world.grants,
            linked=model.LIBRARY.declarations,
            provider=world.raw if provider is None else provider,
            registry=lifecycle_registry(world.host.key_registry),
            proof=world.proof,
            loan_ref=_ref(world, LOAN, loan_key),
            book_ref=_ref(world, BOOK, book_key),
            request_key=request_key,
            scopes=(SCOPE,),
        )
    except LoanLendRefused:
        return "REFUSED"
    return str(result.attempt.code)


def _retire(world: _World, definition: DefinitionKey, key: str, expected_revision: int) -> None:
    lifecycle_registry(world.host.key_registry).retire(
        KeyEntry(definition, TENANT, key), expected_revision=expected_revision
    )


def _typed_loans(world: _World) -> tuple[tuple[str, ...], int | None]:
    grant = ReadGrant(LIBRARIAN, LOAN, TENANT, (SCOPE,), f"{LOAN.identity}.read")
    page = world.raw.fetch(
        QueryRequest(
            definition=LOAN,
            grant=grant,
            predicate=None,
            order=OrderBy("label"),
            after=None,
            limit=50,
            count_requested=True,
            traverse=None,
            cursor_scope="",
            active=lifecycle_registry(world.host.key_registry).active_set(LOAN),
        )
    )
    return tuple(row.key for row in page.rows), page.count


def _walk(
    consumer: GovernedReadConsumer, *, limit: int = 1
) -> tuple[tuple[str, ...], tuple[int | None, ...], dict[str, str]]:
    keys: list[str] = []
    counts: list[int | None] = []
    handles: dict[str, str] = {}
    cursor: str | None = None
    for _ in range(20):
        page = consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=limit, cursor=cursor)
        keys.extend(row.key for row in page.rows)
        counts.append(page.count)
        handles.update({row.key: row.handle for row in page.rows})
        cursor = page.next_cursor
        if cursor is None:
            return tuple(keys), tuple(counts), handles
    raise AssertionError("pagination did not terminate")


def _insert_canary(world: _World) -> None:
    physical = world.physical
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            f'INSERT INTO "{physical["book_table"]}" '
            f'("{physical["key"]}", "{physical["tenant"]}", "{physical["scope"]}", '
            f'"label", "rank", "{physical["revision"]}") '
            "VALUES (?, ?, ?, ?, ?, 1)",
            (CREATED_BOOK, CANARY_TENANT, SCOPE, "canary-book", 99),
        )
        connection.commit()
    lifecycle_registry(world.host.key_registry).issue(KeyEntry(BOOK, CANARY_TENANT, CREATED_BOOK))


def _resolve_refused(
    consumer: GovernedReadConsumer, definition: DefinitionKey, handle: str
) -> bool:
    try:
        consumer.resolve(definition, handle)
    except RouteUnavailable:
        return True
    return False


def probe() -> dict[str, object]:
    before = set(sys.modules)
    from examples.governed_read import consumer, loan_creation_write, loan_lending, mapping
    from examples.governed_read import wiring as staged_wiring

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

    staged = (consumer, mapping, staged_wiring, loan_creation_write, loan_lending)
    leaked = sorted(
        name
        for name in set(sys.modules) - before
        if name.split(".")[0] in ("examples", "conformance", "tests")
        and not under_app(sys.modules[name])
    )
    write_source = Path(loan_creation_write.__file__).resolve()
    return {
        "installed_from_site_packages": any(
            origin.is_relative_to(site) and site.is_relative_to(environment) for site in site_dirs
        ),
        "inventory": [[name, version] for name, version in inventory],
        "app_modules_from_stage": all(under_app(module) for module in staged),
        "loan_write_sha256": "sha256:" + hashlib.sha256(write_source.read_bytes()).hexdigest(),
        "checkout_leaks": leaked,
    }


def _journey_readback(world: _World) -> dict[str, object]:
    consumer = GovernedReadConsumer(world.host)
    keys, counts, handles = _walk(consumer)
    discovered = consumer.read(model.MEMBER, target=model.BOOK, limit=10)
    loan_source = consumer.read(model.LOAN, links=("book",), limit=10)
    typed_keys, typed_count = _typed_loans(world)
    resolved = consumer.resolve(model.BOOK, handles[CREATED_BOOK])
    return {
        "walk_keys": list(keys),
        "walk_counts": list(counts),
        "discovery_keys": [row.key for row in discovered.rows],
        "loan_source_keys": [row.key for row in loan_source.rows],
        "typed_loan_keys": list(typed_keys),
        "typed_count": typed_count,
        "function": consumer.call_function().result,
        "resolved": {"key": resolved.key, "fields": dict(resolved.fields)},
    }


def _journey_retire(world: _World) -> dict[str, object]:
    consumer = GovernedReadConsumer(world.host)
    first_page = consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=1)
    pre_retire_cursor = first_page.next_cursor
    _keys, _counts, handles = _walk(consumer)
    _retire(world, LOAN, CREATED_LOAN, expected_revision=2)
    continuation = consumer.read(
        model.MEMBER, links=model.LIBRARY.links, limit=1, cursor=pre_retire_cursor
    )
    keys_after, counts_after, _handles_after = _walk(consumer)
    loan_source_after = consumer.read(model.LOAN, links=("book",), limit=10)
    typed_after, typed_count_after = _typed_loans(world)
    function_after_loan = consumer.call_function().result
    b3_handle_refused = _resolve_refused(consumer, model.BOOK, handles[CREATED_BOOK])

    pre_alternate_cursor = consumer.read(
        model.MEMBER, links=model.LIBRARY.links, limit=1
    ).next_cursor
    _retire(world, LOAN, "L-1", expected_revision=1)
    continued = consumer.read(
        model.MEMBER, links=model.LIBRARY.links, limit=1, cursor=pre_alternate_cursor
    )
    _keys_alt, _counts_alt, handles_alt = _walk(consumer)

    _retire(world, BOOK, "B-1", expected_revision=1)
    keys_final, counts_final, _handles_final = _walk(consumer)
    return {
        "continuation_keys": [row.key for row in continuation.rows],
        "continuation_count": continuation.count,
        "continuation_has_cursor": continuation.next_cursor is not None,
        "after_loan_keys": list(keys_after),
        "after_loan_counts": list(counts_after),
        "loan_source_after_keys": [row.key for row in loan_source_after.rows],
        "typed_after_keys": list(typed_after),
        "typed_after_count": typed_count_after,
        "function_after_loan": function_after_loan,
        "b3_handle_refused": b3_handle_refused,
        "continued_keys": [row.key for row in continued.rows],
        "continued_count": continued.count,
        "alternate_keys": list(_keys_alt),
        "final_keys": list(keys_final),
        "final_counts": list(counts_final),
        "function_final": consumer.call_function().result,
        "b1_handle_refused": _resolve_refused(consumer, model.BOOK, handles_alt["B-1"]),
    }


def _admission_refused(world: _World, *, tenant: str, scope: str) -> bool:
    try:
        _admit(world, member="M-2", tenant=tenant, scope=scope)
    except LoanCreationAdmissionRefused as exc:
        return str(exc) == REFUSAL
    return False


def _create_refused(world: _World, *, key: str, member: str) -> bool:
    try:
        create_loan(
            admission=_admit(world, member=member),
            key=key,
            provider=world.raw,
            registry=lifecycle_registry(world.host.key_registry),
            layout=world.loan_layout,
        )
    except LoanCreationRefused as exc:
        return str(exc) == REFUSAL
    return False


def _denial_attempt(world: _World) -> dict[str, object]:
    reader_refused = False
    try:
        admit_loan_creation(
            boundary=PrincipalBoundary(world.host.policy),
            ticket=world.host.session,
            child=wiring.CHILD,
            channel=wiring.CHANNEL,
            grants=world.host.grants,
            values=normalize_loan_creation({"label": "loan-new", "member": "M-2"}),
            tenant=TENANT,
            scope=SCOPE,
        )
    except LoanCreationAdmissionRefused as exc:
        reader_refused = str(exc) == REFUSAL
    missing_member_refused = _create_refused(world, key=CREATED_LOAN, member="M-404")
    try:
        _retire(world, MEMBER, "M-2", expected_revision=1)
        inactive_member_refused = _create_refused(world, key=CREATED_LOAN, member="M-2")
    except HostKeyRegistryError:
        inactive_member_refused = False
    return {
        "reader_refused": reader_refused,
        "wrong_scope_refused": _admission_refused(world, tenant=TENANT, scope=OTHER_SCOPE),
        "wrong_tenant_refused": _admission_refused(world, tenant=OTHER_TENANT, scope=SCOPE),
        "missing_member_refused": missing_member_refused,
        "inactive_member_refused": inactive_member_refused,
    }


def _revoke_at_write(world: _World, field: str) -> SQLiteProvider:
    fired: list[bool] = []

    def observer(_statement: WriteStatement) -> None:
        if fired:
            return
        fired.append(True)
        world.host.authority.revoke_permission(
            LIBRARIAN, TENANT, "write", LOAN.identity, field, SCOPE, actor="operator"
        )

    return SQLiteProvider(
        world.host.database,
        model.SESSION,
        bindings_for(model.LIBRARY, world.layout_name),
        write_observer=observer,
    )


def _rollback_attempt(world: _World) -> dict[str, object]:
    create_refused = _create_refused(world, key="L-10", member="M-2")
    lend_code = _lend(
        world,
        CREATED_LOAN,
        "B-2",
        "rollback-lend-1",
        provider=_revoke_at_write(world, "book"),
    )
    return {"create_refused": create_refused, "lend_code": lend_code}


def _drift_attempt(world: _World) -> dict[str, object]:
    consumer = GovernedReadConsumer(world.host)
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(
            "DELETE FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = 'L-2'",
            (LOAN.identity, TENANT),
        )
        connection.commit()
    read_refused = False
    try:
        consumer.read(model.MEMBER, links=model.LIBRARY.links, limit=10)
    except RouteUnavailable:
        read_refused = True
    function_refused = False
    try:
        consumer.call_function()
    except RouteUnavailable:
        function_refused = True
    typed_refused = False
    try:
        _typed_loans(world)
    except ActiveSetUnavailable:
        typed_refused = True
    physical = world.physical
    with closing(sqlite3.connect(world.host.database)) as connection:
        connection.execute(f'ALTER TABLE "{physical["loan_table"]}" ADD COLUMN "drift_note" TEXT')
        connection.commit()
    lend_code = _lend(world, "L-4", "B-2", "drift-lend-2")
    return {
        "read_refused": read_refused,
        "function_refused": function_refused,
        "typed_refused": typed_refused,
        "lend_code": lend_code,
    }


def run(vector: str, phase: str, layout_name: str, root: Path) -> dict[str, object]:
    wiring_layout, loan_layout, link_layout, physical = _layout(layout_name)
    if vector == "probe":
        return probe()
    if phase == "setup":
        world = _make_world(root, wiring_layout, loan_layout, link_layout, physical, create=True)
        if vector == "journey":
            _insert_canary(world)
            _create_draft(world)
            code = _lend(world, CREATED_LOAN, CREATED_BOOK, "journey-lend-1")
            return {"created": True, "lent_code": code}
        if vector == "denial":
            return {"setup": True}
        if vector == "rollback":
            _create_draft(world)
            with closing(sqlite3.connect(world.host.database)) as connection:
                connection.execute(
                    "CREATE TRIGGER loan_create_sabotage BEFORE INSERT "
                    "ON codology_host_key_registry "
                    "BEGIN SELECT RAISE(ABORT, 'fixture sabotage') WHERE EXISTS "
                    f'(SELECT 1 FROM "{physical["loan_table"]}" '
                    f'WHERE "{physical["tenant"]}" = NEW.tenant '
                    f'AND "{physical["key"]}" = NEW.canonical_key); END'
                )
                connection.commit()
            return {"created": True, "trigger_installed": True}
        if vector == "drift":
            _create_draft(world)
            code = _lend(world, CREATED_LOAN, CREATED_BOOK, "drift-lend-1")
            return {"created": True, "lent_code": code}
    if phase in ("readback", "retire", "fresh", "attempt"):
        world = _make_world(root, wiring_layout, loan_layout, link_layout, physical, create=False)
        if vector == "journey" and phase == "readback":
            return _journey_readback(world)
        if vector == "journey" and phase == "retire":
            return _journey_retire(world)
        if vector == "journey" and phase == "fresh":
            consumer = GovernedReadConsumer(world.host)
            keys, counts, _handles = _walk(consumer)
            typed_keys, typed_count = _typed_loans(world)
            return {
                "walk_keys": list(keys),
                "walk_counts": list(counts),
                "typed_loan_keys": list(typed_keys),
                "typed_count": typed_count,
                "function": consumer.call_function().result,
            }
        if vector == "denial" and phase == "attempt":
            return _denial_attempt(world)
        if vector == "rollback" and phase == "attempt":
            return _rollback_attempt(world)
        if vector == "drift" and phase == "attempt":
            return _drift_attempt(world)
    raise ValueError("unknown vector/phase")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", choices=("standard", "field-remapped"), required=True)
    parser.add_argument(
        "--vector",
        choices=("probe", "journey", "denial", "rollback", "drift"),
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
