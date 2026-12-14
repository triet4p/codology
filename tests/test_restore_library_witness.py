"""Library witness on a restored copy (lab-host level, both layouts).

The lent loan is issued a durable locator, a spare book key is retired
through the real registry, and the business/locator stores are backed
up through the SQLite backup API and restored into a fresh scratch
root with the live authority/trust stores attached. Only then does a
fresh host return the loan on the restored copy under its stored pin.
An installed-candidate Library restore is not claimed here.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from loan_durable_return_support import (
    CREATED_BOOK,
    CREATED_LOAN,
    CREATED_MEMBER,
    LIBRARIAN,
    PIN_REFERENCE,
    RETURNED_ROW,
    CountingReader,
    build_invoker,
    build_lent_world,
    observe_business,
    observe_record,
    open_ticket,
)
from loan_durable_return_support import LAYOUTS as LIB_LAYOUTS
from loan_durable_return_support import NAMESPACE as LIB_NAMESPACE
from loan_durable_return_support import (
    RESOLVER_HOST as LIB_RESOLVER_HOST,
)
from loan_durable_return_support import TRUST_ROOT as LIB_TRUST_ROOT
from pending_restart_support import PINNED_REVISION
from restore_open_support import CASES, backup_db, record_case, ro_connect, sha256_file

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.host.authority.keys import HostKeyRegistryError
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.read.typed_object import KeyEntry
from examples.governed_read import model as library_model
from examples.governed_read import wiring as library_wiring
from examples.governed_read.loan_durable_return import LoanExactReader
from examples.governed_read.loan_link_mapping import LoanLinkLayout, prove_loan_link_write_binding
from examples.governed_read.loan_mapping import LoanLayout
from examples.governed_read.mapping import SCOPE as LIB_SCOPE
from examples.governed_read.mapping import TENANT as LIB_TENANT
from examples.governed_read.mapping import bindings_for as lib_bindings_for
from examples.governed_read.model import BOOK as LIB_BOOK
from examples.governed_read.model import LOAN as LIB_LOAN
from examples.governed_read.model import RETURN as LIB_RETURN
from examples.governed_read.model import SESSION as LIB_SESSION


@pytest.fixture(autouse=True, scope="session")
def _write_restore_report() -> Iterator[None]:
    yield
    report_path = os.environ.get("CODOLOGY_RESTORE_OPEN_REPORT")
    if report_path:
        payload = {
            "pinned_revision": PINNED_REVISION,
            "domain": "procurement_finance",
            "layout": "field",
            "library_domain": "library",
            "library_layouts": ["standard", "remapped"],
            "claims": CASES,
        }
        Path(report_path).write_text(
            json.dumps(payload, sort_keys=True, indent=1) + "\n", encoding="utf-8"
        )


@pytest.mark.parametrize(("layout_name", "loan_layout", "link_layout", "physical"), LIB_LAYOUTS)
def test_library_witness_returns_on_restored_copy(
    tmp_path: Path,
    layout_name: str,
    loan_layout: LoanLayout,
    link_layout: LoanLinkLayout,
    physical: dict[str, str],
) -> None:
    live_root = tmp_path / "library-live"
    world = build_lent_world(live_root, layout_name, loan_layout, link_layout, physical)
    database = world.host.database

    # Retire the unused seeded book B-2 through the real registry.
    with closing(ro_connect(database)) as connection:
        book_row = connection.execute(
            f'SELECT "{physical["tenant"]}", "{physical["key"]}", "{physical["scope"]}", '
            f'"{physical["label"]}", "{physical["rank"]}", "{physical["revision"]}" '
            f'FROM "{physical["book_table"]}" WHERE "{physical["key"]}" = \'B-2\''
        ).fetchone()
    expected_book_row = (
        (LIB_TENANT, "B-2", LIB_SCOPE, "manual", 1, 1)
        if layout_name == "primary"
        else (LIB_TENANT, "B-2", LIB_SCOPE, "manual-v2", 4, 1)
    )
    assert tuple(book_row) == expected_book_row, book_row
    world.host.lifecycle_registry.retire(KeyEntry(LIB_BOOK, LIB_TENANT, "B-2"), expected_revision=1)

    locator = world.issuer.issue(CREATED_LOAN, "restore-witness-issue")
    before = observe_business(database, physical)
    lent_row = (
        LIB_TENANT,
        CREATED_LOAN,
        LIB_SCOPE,
        "loan-new",
        "LENT",
        2,
        CREATED_MEMBER,
        CREATED_BOOK,
    )
    assert lent_row in before
    record_before = observe_record(world.store_path, locator, LIB_RESOLVER_HOST)
    assert record_before.pin_reference == PIN_REFERENCE
    assert record_before.target.canonical_key == CREATED_LOAN
    assert record_before.target.observed_revision == 2
    assert record_before.target.definition_identity == LIB_LOAN.identity
    live_hashes = {
        "business": sha256_file(database),
        "store": sha256_file(world.store_path),
    }

    backup_dir = tmp_path / "library-backup"
    backup_dir.mkdir(parents=True)
    backup_db(database, backup_dir / database.name)
    backup_db(world.store_path, backup_dir / world.store_path.name)
    authority_name = f"{database.stem}-authority.sqlite3"
    scratch = tmp_path / "library-scratch"
    assert not scratch.exists()
    scratch.mkdir(parents=True)
    shutil.copy2(backup_dir / database.name, scratch / database.name)
    shutil.copy2(backup_dir / world.store_path.name, scratch / world.store_path.name)
    backup_db(database.parent / authority_name, scratch / authority_name)
    backup_db(world.trust_path, scratch / world.trust_path.name)

    restored_database = scratch / database.name
    assert observe_business(restored_database, physical) == before
    record_after = observe_record(scratch / world.store_path.name, locator, LIB_RESOLVER_HOST)
    assert record_after.pin_reference == record_before.pin_reference
    assert record_after.target.canonical_key == record_before.target.canonical_key
    assert record_after.target.observed_revision == record_before.target.observed_revision
    assert record_after.audience == record_before.audience
    assert record_after.issuer_id == record_before.issuer_id

    host2 = library_wiring.build(scratch, library_model.LIBRARY, layout=layout_name, create=False)
    assert host2.key_registry.permits(LIB_BOOK, LIB_TENANT, "B-2") is False
    assert host2.key_registry.permits(LIB_LOAN, LIB_TENANT, CREATED_LOAN) is True
    try:
        host2.lifecycle_registry.issue(KeyEntry(LIB_BOOK, LIB_TENANT, "B-2"))
    except HostKeyRegistryError as error:
        assert "cannot be issued again" in str(error), error
    else:
        raise AssertionError("retired book key reissued on restored copy")

    raw2 = SQLiteProvider(
        host2.database, LIB_SESSION, lib_bindings_for(library_model.LIBRARY, layout_name)
    )
    proof2 = prove_loan_link_write_binding(
        linked=library_model.LIBRARY.declarations,
        bindings=lib_bindings_for(library_model.LIBRARY, layout_name),
        database=host2.database,
        provider=raw2,
        layout=link_layout,
    )
    store2 = SQLiteDurableLocatorStore(
        scratch / world.store_path.name, namespace_id=LIB_NAMESPACE, trust_root=LIB_TRUST_ROOT
    )
    trust2 = ResolverTrustStore(scratch / world.trust_path.name)
    ticket2, grants2 = open_ticket(host2, LIBRARIAN, LIB_TENANT)
    restored_world = replace(
        world,
        host=host2,
        raw=raw2,
        proof=proof2,
        store=store2,
        trust=trust2,
        store_path=scratch / world.store_path.name,
        trust_path=scratch / world.trust_path.name,
        reader=CountingReader(LoanExactReader(host2.database, proof2.layout)),
    )
    invoker = build_invoker(restored_world, ticket=ticket2, grants=grants2)
    result = invoker.return_from_locator(
        locator, request_key=f"restore-witness-return-{layout_name}", grants=grants2
    )
    assert result.attempt.code == "COMMITTED", result.attempt
    after = observe_business(restored_database, physical)
    assert RETURNED_ROW in after
    assert lent_row not in after
    return_rows = [r for r in after if len(r) == 6 and r[2] == LIB_RETURN.identity]
    assert return_rows == [
        (
            LIB_TENANT,
            LIBRARIAN,
            LIB_RETURN.identity,
            f"restore-witness-return-{layout_name}",
            "1.0.0",
            "COMMITTED",
        )
    ], return_rows
    with closing(ro_connect(restored_database)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM outbox").fetchone() == (0,)
    assert observe_business(database, physical) == before
    assert sha256_file(database) == live_hashes["business"]
    assert sha256_file(world.store_path) == live_hashes["store"]

    record_case(
        "library_witness_restored_return",
        layout=layout_name,
        proof_level="lab_host_witness",
        installed_library_restore="not_evaluated",
        pin_reference=record_before.pin_reference,
        locator_key=record_before.target.canonical_key,
        locator_observed_revision=record_before.target.observed_revision,
        locator_audience=record_before.audience,
        locator_issuer=record_before.issuer_id,
        retired_book_key="B-2",
        retired_book_permits_after_restore=False,
        return_status="COMMITTED",
        ledger_return_rows=1,
        outbox_rows=0,
        live_originals_byte_identical=True,
        return_action=f"{LIB_RETURN.identity}@{LIB_RETURN.version}",
    )
