from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.authority.session import SessionGrantSet
from codology.host.read.authority import HostReadSnapshot
from codology.host.read.durable_issuer import DurableLocatorIssueRefused, HostDurableLocatorIssuer
from codology.host.read.link import LINK_QUERY_TOOL_NAME
from codology.host.read.operation_pin import OperationIdentity
from codology.host.rpc import HostToolCall
from codology.read.durable_locator import (
    DurableLocatorError,
    DurableLocatorRecord,
    DurableLocatorStore,
    LocatorCommitUnknown,
)
from codology.read.query import Issuance, QueryRow
from examples.governed_read import model, wiring
from examples.governed_read.mapping import SCOPE, TENANT
from examples.governed_read.wiring import SUBJECT

NAMESPACE = "workspace-a"
ISSUER = "issuer-a"
AUDIENCE = "resolver-b"
ISSUER_CREDENTIAL = "issuer-credential-that-is-independent-0002"
TRUST_ROOT = b"independent durable locator trust root 000000000000000000000"
PIN = "trusted-pin-abc"
NOW = 10_000.0


def _issuer_setup(
    root: Path,
    store_override: object | None = None,
    *,
    wrapper_factory: Callable[[SQLiteDurableLocatorStore], object] | None = None,
    operation: object | None = None,
    pins: object | None = None,
):
    root.mkdir(parents=True, exist_ok=True)
    store_path = root / "locators.sqlite3"
    store = SQLiteDurableLocatorStore(store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT)
    store.initialize()
    trust = ResolverTrustStore(root / "resolver-trust.sqlite3")
    trust.initialize()
    trust.enroll(
        host_id=ISSUER,
        role="issuer",
        namespace=NAMESPACE,
        audience=AUDIENCE,
        credential=ISSUER_CREDENTIAL,
        expires_at=NOW + 100,
    )
    if wrapper_factory is not None:
        issuer_store = cast(DurableLocatorStore, wrapper_factory(store))
    else:
        issuer_store = (
            store if store_override is None else cast(DurableLocatorStore, store_override)
        )
    issuer = HostDurableLocatorIssuer(
        issuer_store,
        trust,
        namespace_id=NAMESPACE,
        issuer_credential=ISSUER_CREDENTIAL,
        host_namespace="library-host-a",
        lineage="workflow-a",
        pin_reference=PIN,
        operation=operation,  # type: ignore[arg-type]
        pins=pins,  # type: ignore[arg-type]
        clock=lambda: NOW,
    )
    host = wiring.build(root / "business", model.LIBRARY, durable_issuer=issuer)
    return store_path, store, trust, issuer, host


def _issue(host: wiring.ExampleHost, **extra: object):
    arguments: dict[str, object] = {
        "source": model.MEMBER.identity,
        "links": model.LIBRARY.links,
        "limit": 10,
        "count": True,
        "durable": True,
        "operation_ref": "issue-operation-1",
    }
    arguments.update(extra)
    return host.link_tools.dispatch(
        HostToolCall("issue-call", "toolu-issue-call", LINK_QUERY_TOOL_NAME, arguments),
        host.grants,
    )


def test_governed_read_returns_locator_after_observer_confirms_exact_record_and_pin(
    tmp_path: Path,
) -> None:
    store_path, _, _, _, host = _issuer_setup(tmp_path)

    reply = _issue(host)

    assert not reply.is_error
    payload = json.loads(reply.texts[0])
    assert set(payload) == {"rows", "count", "next_cursor"}
    assert payload["count"] == 2
    first, second = payload["rows"]
    assert all(set(item) == {"locator"} for item in payload["rows"])
    locator = first["locator"]
    assert isinstance(locator, str) and locator and not locator.startswith("hlref_")

    observer = SQLiteDurableLocatorStore(store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT)
    record = observer.get(locator, namespace_id=NAMESPACE, audience=AUDIENCE)
    assert record.issuer_id == ISSUER
    assert record.lineage == "workflow-a"
    assert record.audience == AUDIENCE
    assert record.pin_reference == PIN
    assert record.target.kind == "object"
    assert record.target.definition_identity == model.BOOK.identity
    assert record.target.definition_version == model.BOOK.version
    assert record.target.host_namespace == "library-host-a"
    assert record.target.tenant == TENANT
    assert record.target.scope == SCOPE
    assert record.target.canonical_key == "B-2"
    assert record.target.observed_revision == 1

    second_locator = second["locator"]
    second_record = observer.get(second_locator, namespace_id=NAMESPACE, audience=AUDIENCE)
    assert second_record.pin_reference == PIN
    assert second_record.target.canonical_key == "B-1"


def test_raw_claims_and_session_handle_cannot_request_durable_issuance(tmp_path: Path) -> None:
    store_path, _, _, _, host = _issuer_setup(tmp_path)

    for claims in (
        {"tenant": TENANT},
        {"canonical_key": "B-2"},
        {"key": "B-2"},
        {"issuer_id": ISSUER},
        {"audience": AUDIENCE},
        {"handle": "hlref_session-only"},
    ):
        reply = _issue(host, **claims)
        assert reply.is_error

    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0


def test_wrong_tenant_or_unproven_row_origin_is_refused(tmp_path: Path) -> None:
    _, _, _, issuer, host = _issuer_setup(tmp_path)
    arguments = {
        "source": model.MEMBER.identity,
        "links": model.LIBRARY.links,
        "limit": 10,
        "count": False,
        "durable": True,
    }
    snapshot_method = host.link_tools._snapshot  # pyright: ignore[reportPrivateUsage]
    snapshot = snapshot_method(arguments, host.grants)
    foreign_row = QueryRow.issue(
        model.BOOK,
        "B-2",
        1,
        {},
        provenance=Issuance("another-tenant", (SCOPE,)),
    )

    durable_origin = host.link_tools._durable_origin  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(DurableLocatorIssueRefused):
        issuer.issue(
            foreign_row,
            snapshot,
            origin=durable_origin,
            operation_ref="op-1",
        )
    with pytest.raises(DurableLocatorIssueRefused):
        issuer.issue(
            QueryRow.issue(model.BOOK, "B-2", 1, {}, provenance=Issuance(TENANT, (SCOPE,))),
            snapshot,
            origin=object(),
            operation_ref="op-1",
        )


def test_revoked_read_grant_refuses_before_persistence(tmp_path: Path) -> None:
    store_path, _, _, _, host = _issuer_setup(tmp_path)
    host.authority.revoke_permission(
        SUBJECT, TENANT, "query", model.BOOK.identity, "read", SCOPE, actor="operator"
    )

    reply = _issue(host)

    assert reply.is_error
    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0


def test_read_grant_revoked_after_query_prevents_durable_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_path, _, _, _, host = _issuer_setup(tmp_path)
    snapshot = host.link_tools._snapshot  # pyright: ignore[reportPrivateUsage]
    revoked = False

    def snapshot_then_revoke(
        arguments: Mapping[str, object], grants: SessionGrantSet
    ) -> HostReadSnapshot:
        nonlocal revoked
        result = snapshot(arguments, grants)
        if not revoked:
            revoked = True
            host.authority.revoke_permission(
                SUBJECT, TENANT, "query", model.BOOK.identity, "read", SCOPE, actor="operator"
            )
        return result

    monkeypatch.setattr(host.link_tools, "_snapshot", snapshot_then_revoke)
    reply = _issue(host)

    assert reply.is_error
    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0


def test_revoked_issuer_enrollment_refuses_before_persistence(tmp_path: Path) -> None:
    store_path, _, trust, _, host = _issuer_setup(tmp_path)
    trust.revoke(ISSUER)

    reply = _issue(host)

    assert reply.is_error
    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0


def test_unknown_commit_neither_returns_nor_reissues_locator(tmp_path: Path) -> None:
    class CommitThenUnknown:
        def __init__(self, delegate: SQLiteDurableLocatorStore) -> None:
            self.delegate = delegate
            self.first = True

        def __getattr__(self, name: str) -> object:
            return getattr(self.delegate, name)

        def persist_batch(self, entries: list[tuple[DurableLocatorRecord, str]]) -> tuple[str, ...]:
            locators = self.delegate.persist_batch(entries)
            if self.first:
                self.first = False
                raise LocatorCommitUnknown("simulated uncertain commit")
            return locators

    store_path = tmp_path / "locators.sqlite3"
    delegate = SQLiteDurableLocatorStore(store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT)
    delegate.initialize()
    wrapper = CommitThenUnknown(delegate)
    _, _, _, _, host = _issuer_setup(tmp_path, wrapper)

    first = _issue(host)
    retry = _issue(host)
    assert first.texts == retry.texts == ("link read refused",)

    assert first.is_error and retry.is_error
    with sqlite3.connect(store_path) as connection:
        # The page committed atomically; the retry added no second record.
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 2
        assert connection.execute("SELECT count(*) FROM durable_locator_pin").fetchone()[0] == 2


class _EmptyPins:
    """A host catalog that holds no exact operation pin."""

    def find(self, pin_reference: str) -> None:
        return None


def test_issuer_verifies_the_configured_pin_before_persisting(tmp_path: Path) -> None:
    store_path, _, _, _, host = _issuer_setup(
        tmp_path,
        operation=OperationIdentity("library.issue", "1.0.0", "Action"),
        pins=_EmptyPins(),
    )

    reply = _issue(host)

    assert reply.is_error
    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0


def test_failed_page_persists_nothing_and_the_same_operation_can_retry(
    tmp_path: Path,
) -> None:
    class FailFirstBatch:
        def __init__(self, delegate: SQLiteDurableLocatorStore) -> None:
            self.delegate = delegate
            self.failed = False

        def __getattr__(self, name: str) -> object:
            return getattr(self.delegate, name)

        def persist_batch(
            self, entries: Sequence[tuple[DurableLocatorRecord, str]]
        ) -> tuple[str, ...]:
            if not self.failed:
                self.failed = True
                raise DurableLocatorError("store unavailable before commit")
            return self.delegate.persist_batch(entries)

    store_path, _, _, _, host = _issuer_setup(tmp_path, wrapper_factory=FailFirstBatch)

    first = _issue(host)
    assert first.is_error
    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0

    retry = _issue(host)
    assert not retry.is_error
    assert len(json.loads(retry.texts[0])["rows"]) == 2
    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 2


def test_lost_ambiguity_marker_still_blocks_reissue_until_reconcile(
    tmp_path: Path,
) -> None:
    class LostMarker:
        def __init__(self, delegate: SQLiteDurableLocatorStore) -> None:
            self.delegate = delegate
            self.first = True

        def __getattr__(self, name: str) -> object:
            return getattr(self.delegate, name)

        def persist_batch(
            self, entries: Sequence[tuple[DurableLocatorRecord, str]]
        ) -> tuple[str, ...]:
            locators = self.delegate.persist_batch(entries)
            if self.first:
                self.first = False
                delegate_path = self.delegate._path  # pyright: ignore[reportPrivateUsage]
                with sqlite3.connect(delegate_path) as connection:
                    connection.execute("DELETE FROM durable_locator_pending")
                    connection.commit()
                raise LocatorCommitUnknown("acknowledgement and marker lost")
            return locators

        def mark_ambiguous(self, entries: object) -> None:
            raise DurableLocatorError("marker store unavailable")

    store_path, _, _, issuer, host = _issuer_setup(tmp_path, wrapper_factory=LostMarker)

    first = _issue(host)
    assert first.is_error
    pending = issuer.pending_operations()
    assert len(pending) == 2

    blocked = _issue(host, operation_ref="issue-operation-2")
    assert blocked.is_error
    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 2

    recovered = [issuer.reconcile(operation_id) for operation_id in pending]
    assert all(locator is not None for locator in recovered)
    assert issuer.pending_operations() == ()

    minted = _issue(host, operation_ref="issue-operation-2")
    assert not minted.is_error
    assert len(json.loads(minted.texts[0])["rows"]) == 2
    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 4
