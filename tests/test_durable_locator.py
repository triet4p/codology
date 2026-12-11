from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.host.authority.resolver_trust import HostResolverBoundary, ResolverTrustStore
from codology.read.durable_locator import (
    DurableLocatorError,
    DurableLocatorRecord,
    LocatorCommitUnknown,
    LocatorTarget,
    new_locator_record,
)

NAMESPACE = "workspace-a"
AUDIENCE = "resolver-b"
ROOT = b"host-owned trust root with enough independent entropy 000000"


def store(path: Path, root: bytes = ROOT) -> SQLiteDurableLocatorStore:
    result = SQLiteDurableLocatorStore(path, namespace_id=NAMESPACE, trust_root=root)
    result.initialize()
    return result


def record(*, record_id: str | None = None, format_version: int = 1) -> DurableLocatorRecord:
    result = new_locator_record(
        namespace_id=NAMESPACE,
        issuer_id="issuer-a",
        lineage="workflow-123",
        audience=AUDIENCE,
        target=LocatorTarget(
            kind="object",
            definition_identity="procurement.PurchaseOrder",
            definition_version="2.1",
            host_namespace="identity-a",
            tenant="tenant-a",
            canonical_key="po-42",
            scope="scope-a",
            observed_revision=7,
        ),
        pin_reference="pin-abc",
    )
    if record_id is None and format_version == 1:
        return result
    from dataclasses import replace

    return replace(result, record_id=record_id or result.record_id, format_version=format_version)


def test_locator_commits_reopens_and_keeps_pin_separate(tmp_path: Path) -> None:
    database = tmp_path / "locator.sqlite"
    locator_store = store(database)
    issued = record()
    assert locator_store.persist(issued, "op-1") == issued.record_id

    reopened = store(database)
    recovered = reopened.get(issued.record_id, namespace_id=NAMESPACE, audience=AUDIENCE)
    assert recovered == issued
    assert recovered.target.definition_version == "2.1"
    assert recovered.target.observed_revision == 7
    with sqlite3.connect(database) as observer:
        pin = observer.execute(
            "SELECT record_id FROM durable_locator_pin WHERE pin_reference = 'pin-abc'"
        ).fetchone()
        payload = observer.execute(
            "SELECT payload FROM durable_locator_record WHERE record_id = ?", (issued.record_id,)
        ).fetchone()[0]
    assert pin == (issued.record_id,)
    assert json.loads(payload)["pin_reference"] == "pin-abc"
    payload_fields = set(json.loads(payload))
    assert not {"credential", "grant", "principal", "provider_connection"} & payload_fields


def test_pin_reference_migration_preserves_rows_and_allows_reuse(tmp_path: Path) -> None:
    database = tmp_path / "locator.sqlite"
    original = store(database)
    first = record()
    original.persist(first, "op-1")
    with sqlite3.connect(database) as connection:
        connection.execute("DROP TABLE durable_locator_pin")
        connection.execute(
            "CREATE TABLE durable_locator_pin ("
            "pin_reference TEXT PRIMARY KEY, record_id TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO durable_locator_pin (pin_reference, record_id) VALUES (?, ?)",
            (first.pin_reference, first.record_id),
        )
        connection.execute("PRAGMA user_version = 1")

    migrated = store(database)
    assert migrated.get(first.record_id, namespace_id=NAMESPACE, audience=AUDIENCE) == first
    second = record()
    migrated.persist(second, "op-2")
    assert migrated.get(second.record_id, namespace_id=NAMESPACE, audience=AUDIENCE) == second
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            "SELECT record_id FROM durable_locator_pin WHERE pin_reference = ?",
            (first.pin_reference,),
        ).fetchall()
        version = connection.execute("PRAGMA user_version").fetchone()[0]
    assert {row[0] for row in rows} == {first.record_id, second.record_id}
    assert version == 3


def test_shared_pin_reference_remains_bound_to_each_record(tmp_path: Path) -> None:
    database = tmp_path / "locator.sqlite"
    locator_store = store(database)
    first, second = record(), record()
    locator_store.persist(first, "op-1")
    locator_store.persist(second, "op-2")
    assert locator_store.get(first.record_id, namespace_id=NAMESPACE, audience=AUDIENCE) == first
    assert locator_store.get(second.record_id, namespace_id=NAMESPACE, audience=AUDIENCE) == second

    with sqlite3.connect(database) as connection:
        connection.execute(
            "DELETE FROM durable_locator_pin WHERE pin_reference = ? AND record_id = ?",
            (first.pin_reference, first.record_id),
        )
    with pytest.raises(DurableLocatorError):
        locator_store.get(first.record_id, namespace_id=NAMESPACE, audience=AUDIENCE)
    assert locator_store.get(second.record_id, namespace_id=NAMESPACE, audience=AUDIENCE) == second


def test_locator_refuses_tampered_record_and_wrong_trust_root(tmp_path: Path) -> None:
    database = tmp_path / "locator.sqlite"
    locator_store = store(database)
    issued = record()
    locator_store.persist(issued, "op-1")
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE durable_locator_record SET payload = replace(payload, 'po-42', 'po-99') "
            "WHERE record_id = ?",
            (issued.record_id,),
        )
    with pytest.raises(DurableLocatorError):
        locator_store.get(issued.record_id, namespace_id=NAMESPACE, audience=AUDIENCE)
    with pytest.raises(DurableLocatorError):
        store(database, b"different host trust root material 0000000000000000000000").get(
            issued.record_id, namespace_id=NAMESPACE, audience=AUDIENCE
        )


def test_locator_refuses_unsupported_stored_format(tmp_path: Path) -> None:
    database = tmp_path / "locator.sqlite"
    locator_store = store(database)
    issued = record()
    locator_store.persist(issued, "op-1")
    payload = json.dumps(
        {
            "record_id": issued.record_id,
            "format_version": 999,
            "namespace_id": NAMESPACE,
            "issuer_id": "issuer-a",
            "lineage": "workflow-123",
            "audience": AUDIENCE,
            "target": {},
            "pin_reference": None,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    mac = locator_store._mac  # pyright: ignore[reportPrivateUsage]
    signature = mac(b"record", issued.record_id, payload)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE durable_locator_record SET payload = ?, integrity = ? WHERE record_id = ?",
            (payload, signature, issued.record_id),
        )
    with pytest.raises(DurableLocatorError):
        locator_store.get(issued.record_id, namespace_id=NAMESPACE, audience=AUDIENCE)


@pytest.mark.parametrize("lifecycle", ["revoke", "tombstone"])
def test_locator_lifecycle_refuses_retired_record(tmp_path: Path, lifecycle: str) -> None:
    database = tmp_path / "locator.sqlite"
    locator_store = store(database)
    issued = record()
    locator_store.persist(issued, "op-1")
    getattr(locator_store, lifecycle)(issued.record_id, namespace_id=NAMESPACE)
    with pytest.raises(DurableLocatorError):
        locator_store.get(issued.record_id, namespace_id=NAMESPACE, audience=AUDIENCE)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE durable_locator_lifecycle SET state = 'active' WHERE record_id = ?",
            (issued.record_id,),
        )
    with pytest.raises(DurableLocatorError):
        locator_store.get(issued.record_id, namespace_id=NAMESPACE, audience=AUDIENCE)
    with pytest.raises(DurableLocatorError):
        locator_store.get(issued.record_id, namespace_id=NAMESPACE, audience=AUDIENCE)
    with pytest.raises(DurableLocatorError):
        locator_store.persist(issued, "new-operation")


def test_locator_rejects_duplicate_locator_and_operation_id(tmp_path: Path) -> None:
    locator_store = store(tmp_path / "locator.sqlite")
    issued = record()
    locator_store.persist(issued, "op-1")
    with pytest.raises(DurableLocatorError):
        locator_store.persist(issued, "op-2")
    second = record()
    with pytest.raises(DurableLocatorError):
        locator_store.persist(second, "op-1")


def test_unknown_commit_returns_no_locator_until_host_reconciles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "locator.sqlite"
    locator_store = store(database)
    issued = record()
    connect = sqlite3.connect
    failed_after_commit = False
    wrapped = False

    class CommitAckLost:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self.connection = connection

        def execute(self, sql: str, parameters: tuple[object, ...] = ()) -> sqlite3.Cursor:
            return self.connection.execute(sql, parameters)

        def commit(self) -> None:
            nonlocal failed_after_commit
            self.connection.commit()
            if not failed_after_commit:
                failed_after_commit = True
                raise sqlite3.OperationalError("commit acknowledgment lost")

        def rollback(self) -> None:
            self.connection.rollback()

        def close(self) -> None:
            self.connection.close()

    def connect_with_lost_ack(database: str | Path) -> sqlite3.Connection | CommitAckLost:
        nonlocal wrapped
        connection = connect(database)
        if wrapped:
            return connection
        wrapped = True
        return CommitAckLost(connection)

    monkeypatch.setattr(
        "codology.adapters.sqlite.durable_store.sqlite3.connect", connect_with_lost_ack
    )
    with pytest.raises(LocatorCommitUnknown):
        locator_store.persist(issued, "uncertain-op")
    assert locator_store.reconcile("uncertain-op", namespace_id=NAMESPACE) == issued.record_id
    assert locator_store.reconcile("missing-op", namespace_id=NAMESPACE) is None


def test_existing_host_boundary_authenticates_before_locator_lookup(tmp_path: Path) -> None:
    trust = ResolverTrustStore(tmp_path / "trust.sqlite")
    trust.initialize()
    trust.enroll(
        host_id="resolver-b",
        role="resolver",
        namespace=NAMESPACE,
        audience="resolver-b",
        credential="resolver-credential-0000000000000001",
        expires_at=20_000,
    )
    trust.enroll(
        host_id="issuer-a",
        role="issuer",
        namespace=NAMESPACE,
        audience="resolver-b",
        credential="issuer-credential-0000000000000002",
        expires_at=20_000,
    )
    durable = store(tmp_path / "locator.sqlite")
    issued = record()
    durable.persist(issued, "op-1")
    boundary = HostResolverBoundary(
        trust,
        host_id="resolver-b",
        namespace=NAMESPACE,
        credential="resolver-credential-0000000000000001",
        clock=lambda: 10_000,
    )
    result = boundary.receive(
        issued.record_id,
        issuer_credential="issuer-credential-0000000000000002",
        resolve=lambda locator: durable.get(locator, namespace_id=NAMESPACE, audience=AUDIENCE),
    )
    assert result == issued


def test_tombstone_is_terminal_and_refuses_revocation(tmp_path: Path) -> None:
    locator_store = store(tmp_path / "locator.sqlite")
    issued = record()
    locator_store.persist(issued, "op-1")

    locator_store.tombstone(issued.record_id, namespace_id=NAMESPACE)
    with pytest.raises(DurableLocatorError):
        locator_store.revoke(issued.record_id, namespace_id=NAMESPACE)
    locator_store.tombstone(issued.record_id, namespace_id=NAMESPACE)
    with pytest.raises(DurableLocatorError):
        locator_store.get(issued.record_id, namespace_id=NAMESPACE, audience=AUDIENCE)


def test_pending_without_a_committed_record_reconciles_and_allows_retry(
    tmp_path: Path,
) -> None:
    locator_store = store(tmp_path / "locator.sqlite")
    issued = record()

    locator_store.mark_ambiguous([(issued, "op-uncertain")])
    assert locator_store.pending_operations(namespace_id=NAMESPACE) == ("op-uncertain",)
    with pytest.raises(LocatorCommitUnknown):
        locator_store.persist_batch([(issued, "op-uncertain")])

    reopened = store(tmp_path / "locator.sqlite")
    assert reopened.pending_operations(namespace_id=NAMESPACE) == ("op-uncertain",)
    assert reopened.reconcile("op-uncertain", namespace_id=NAMESPACE) is None
    assert reopened.pending_operations(namespace_id=NAMESPACE) == ()
    assert reopened.persist_batch([(issued, "op-uncertain")]) == (issued.record_id,)
    assert reopened.get(issued.record_id, namespace_id=NAMESPACE, audience=AUDIENCE) == issued


def test_missing_durable_marker_prevents_any_record_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "locator.sqlite"
    locator_store = store(database)
    issued = record()
    connect = sqlite3.connect
    deleted = False

    class MarkerThenDelete:
        def __init__(self, connection: sqlite3.Connection) -> None:
            self.connection = connection

        def execute(self, sql: str, parameters: tuple[object, ...] = ()) -> sqlite3.Cursor:
            return self.connection.execute(sql, parameters)

        def commit(self) -> None:
            nonlocal deleted
            self.connection.commit()
            if not deleted:
                deleted = True
                with connect(database) as observer:
                    observer.execute("DELETE FROM durable_locator_pending")
                    observer.commit()

        def rollback(self) -> None:
            self.connection.rollback()

        def close(self) -> None:
            self.connection.close()

    wrapped = False

    def connect_after_marker_loss(database: str | Path) -> sqlite3.Connection | MarkerThenDelete:
        nonlocal wrapped
        connection = connect(database)
        if not wrapped:
            wrapped = True
            return MarkerThenDelete(connection)
        return connection

    monkeypatch.setattr(
        "codology.adapters.sqlite.durable_store.sqlite3.connect", connect_after_marker_loss
    )
    with pytest.raises(LocatorCommitUnknown):
        locator_store.persist_batch([(issued, "op-1")])
    with connect(database) as observer:
        assert observer.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0
    monkeypatch.undo()
    assert locator_store.persist_batch([(issued, "op-1")]) == (issued.record_id,)
