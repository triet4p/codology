from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import cast

import pytest

from codology.durable_locator import (
    DurableLocatorRecord,
    DurableLocatorStore,
    LocatorCommitUnknown,
    SQLiteDurableLocatorStore,
)
from codology.host_durable_locator import DurableLocatorIssueRefused, HostDurableLocatorIssuer
from codology.host_link_read import LINK_QUERY_TOOL_NAME
from codology.host_resolver_trust import ResolverTrustStore
from codology.host_rpc import HostToolCall
from codology.query import Issuance, QueryRow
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


def _issuer_setup(root: Path, store_override: object | None = None):
    root.mkdir(parents=True, exist_ok=True)
    store_path = root / "locators.sqlite3"
    store = SQLiteDurableLocatorStore(
        store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    )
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
    issuer_store = store if store_override is None else cast(DurableLocatorStore, store_override)
    issuer = HostDurableLocatorIssuer(
        issuer_store,
        trust,
        namespace_id=NAMESPACE,
        issuer_credential=ISSUER_CREDENTIAL,
        host_namespace="library-host-a",
        lineage="workflow-a",
        pin_reference=PIN,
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

    observer = SQLiteDurableLocatorStore(
        store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    )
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
    second_record = observer.get(
        second_locator, namespace_id=NAMESPACE, audience=AUDIENCE
    )
    assert second_record.pin_reference == PIN
    assert second_record.target.canonical_key == "B-1"


def test_raw_claims_and_session_handle_cannot_request_durable_issuance(tmp_path: Path) -> None:
    _, store, _, _, host = _issuer_setup(tmp_path)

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

    with sqlite3.connect(store._path) as connection:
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
    snapshot = host.link_tools._snapshot(arguments, host.grants)
    foreign_row = QueryRow.issue(
        model.BOOK,
        "B-2",
        1,
        {},
        provenance=Issuance("another-tenant", (SCOPE,)),
    )

    with pytest.raises(DurableLocatorIssueRefused):
        issuer.issue(foreign_row, snapshot, origin=host.link_tools._durable_origin)
    with pytest.raises(DurableLocatorIssueRefused):
        issuer.issue(
            QueryRow.issue(model.BOOK, "B-2", 1, {}, provenance=Issuance(TENANT, (SCOPE,))),
            snapshot,
            origin=object(),
        )


def test_revoked_read_grant_refuses_before_persistence(tmp_path: Path) -> None:
    _, store, _, _, host = _issuer_setup(tmp_path)
    host.authority.revoke_permission(
        SUBJECT, TENANT, "query", model.BOOK.identity, "read", SCOPE, actor="operator"
    )

    reply = _issue(host)

    assert reply.is_error
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0

def test_read_grant_revoked_after_query_prevents_durable_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, store, _, _, host = _issuer_setup(tmp_path)
    snapshot = host.link_tools._snapshot
    revoked = False

    def snapshot_then_revoke(arguments: object, grants: object) -> object:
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
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0


def test_revoked_issuer_enrollment_refuses_before_persistence(tmp_path: Path) -> None:
    _, store, trust, _, host = _issuer_setup(tmp_path)
    trust.revoke(ISSUER)

    reply = _issue(host)

    assert reply.is_error
    with sqlite3.connect(store._path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 0

def test_unknown_commit_neither_returns_nor_reissues_locator(tmp_path: Path) -> None:
    class CommitThenUnknown:
        def __init__(self, delegate: SQLiteDurableLocatorStore) -> None:
            self.delegate = delegate
            self.first = True

        def persist(self, record: DurableLocatorRecord, operation_id: str) -> str:
            locator = self.delegate.persist(record, operation_id)
            if self.first:
                self.first = False
                raise LocatorCommitUnknown("simulated uncertain commit")
            return locator

    store_path = tmp_path / "locators.sqlite3"
    delegate = SQLiteDurableLocatorStore(
        store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    )
    delegate.initialize()
    wrapper = CommitThenUnknown(delegate)
    _, _, _, _, host = _issuer_setup(tmp_path, wrapper)

    first = _issue(host)
    retry = _issue(host)
    assert first.texts == retry.texts == ("link read refused",)

    assert first.is_error and retry.is_error
    with sqlite3.connect(store_path) as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM durable_locator_pin").fetchone()[0] == 1
