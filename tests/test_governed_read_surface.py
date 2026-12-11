"""The host-issued Python reader: both route modes, durable locator, refusals."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from host_s9_support import CHANNEL, CHILD, Fixture, build, open_session, revoke

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.adapters.sqlite.exact_read import SQLiteExactReader
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.host.read.durable_issuer import HostDurableLocatorIssuer
from codology.host.read.durable_resolver import (
    DurableResolveContract,
    DurableResolveResource,
    HostDurableLocatorResolver,
)
from codology.host.read.governed_read import GovernedReader, ReadPage, ResolvedRow
from codology.host.read.link import HostLinkReadToolset
from codology.host.rpc import ToolReply
from codology.model.snapshot import DefinitionKey
from codology.read.durable_locator import DurableLocatorError
from codology.read.query import is_issued_ref, issued_provenance
from codology.read.typed_object import KeyEntry
from conformance.link_routes import (
    ROUTE_MIDDLE_KEY,
    ROUTE_SCOPE,
    ROUTE_SOURCE_KEY,
    ROUTE_TARGET_KEY,
    ROUTE_TENANT,
    RouteTarget,
)

NAMESPACE = "surface-namespace"
ISSUER = "surface-issuer"
RESOLVER = "surface-resolver"
ISSUER_CREDENTIAL = "surface-issuer-credential-0001"
RESOLVER_CREDENTIAL = "surface-resolver-credential-0002"
TRUST_ROOT = b"independent durable locator trust root 000000000000000000000"
HOST_NAMESPACE = "surface-host-a"
PIN = "surface-pin"
NOW = 10_000.0


class DurableEnv:
    """One file-backed host with independent issuer and resolver enrollments."""

    def __init__(self, root: Path) -> None:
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
        self.store = SQLiteDurableLocatorStore(
            root / "locators.sqlite3", namespace_id=NAMESPACE, trust_root=TRUST_ROOT
        )
        self.store.initialize()
        self.session = open_session(self.fixture.authority)

    def issuer(self, *, lineage: str = "surface-workflow") -> HostDurableLocatorIssuer:
        """One issuer instance; a toolset may bind each instance once."""
        return HostDurableLocatorIssuer(
            self.store,
            self.trust,
            namespace_id=NAMESPACE,
            issuer_credential=ISSUER_CREDENTIAL,
            host_namespace=HOST_NAMESPACE,
            lineage=lineage,
            pin_reference=PIN,
            clock=lambda: NOW,
        )

    def resolver(
        self,
        *,
        reader: object | None = None,
        allow_current_state: bool = False,
        pin_reference: str | None = PIN,
        clock: Callable[[], float] | None = None,
    ) -> HostDurableLocatorResolver:
        contract = DurableResolveContract(
            authority=self.fixture.read_authority,
            keys=self.fixture.key_registry,
            reader=SQLiteExactReader(self.fixture.provider) if reader is None else reader,  # type: ignore[arg-type]
            resources=(
                DurableResolveResource(
                    ROUTE_TARGET_KEY, RouteTarget, ("label", "rank"), allow_current_state
                ),
            ),
        )
        return HostDurableLocatorResolver(
            contract,
            self.store,
            self.trust,
            namespace_id=NAMESPACE,
            host_id=RESOLVER,
            resolver_credential=RESOLVER_CREDENTIAL,
            host_namespace=HOST_NAMESPACE,
            pin_reference=pin_reference,
            clock=lambda: NOW if clock is None else clock(),
        )

    def tools(
        self,
        *,
        issuer: HostDurableLocatorIssuer | None = None,
        resolver: HostDurableLocatorResolver | None = None,
    ) -> HostLinkReadToolset:
        tools = HostLinkReadToolset(
            self.fixture.link_contract,
            durable_issuer=issuer,
            durable_resolver=resolver,
        )
        tools.bind(
            self.session.ticket,
            child=CHILD,
            channel=CHANNEL,
            policy=self.session.policy,
        )
        return tools


def _reader(
    env: DurableEnv, *, resolve: bool = False
) -> tuple[GovernedReader, HostLinkReadToolset]:
    tools = env.tools(
        issuer=env.issuer(),
        resolver=env.resolver() if resolve else None,
    )
    return GovernedReader(tools, env.session.grants), tools


def _advance_target(path: Path, key: str, *, revision: int, label: str) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE route_targets SET label = ?, version = ? WHERE id = ?",
            (label, revision, key),
        )
        connection.commit()


class SurfaceConsumer:
    """A real in-process consumer that sees only its host-issued reader."""

    def __init__(self, reader: GovernedReader) -> None:
        self._reader = reader

    def run(self) -> tuple[ReadPage, ReadPage, ResolvedRow]:
        explicit = self._reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), limit=10)
        discovered = self._reader.read(ROUTE_SOURCE_KEY, target=ROUTE_TARGET_KEY, limit=10)
        issued = self._reader.issue(
            ROUTE_SOURCE_KEY, operation_ref="surface-issue", links=("children", "target")
        )
        resolved = self._reader.resolve_durable(ROUTE_TARGET_KEY, issued.rows[0].locator)
        return explicit, discovered, resolved


def test_consumer_reads_both_routes_then_one_durable_locator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = DurableEnv(tmp_path)
    reader, _ = _reader(env, resolve=True)

    def _forbidden_dispatch(*args: object, **kwargs: object) -> ToolReply:
        raise AssertionError("the consumer must not use the host callback path")

    monkeypatch.setattr(HostLinkReadToolset, "dispatch", _forbidden_dispatch)

    explicit, discovered, resolved = SurfaceConsumer(reader).run()

    assert [row.key for row in explicit.rows] == ["C-2", "C-1"]
    assert [row.key for row in discovered.rows] == ["C-2", "C-1"]
    assert explicit.count == discovered.count == 2
    assert explicit.rows[0].fields == {"label": "second-target", "rank": 1}
    assert resolved.definition == ROUTE_TARGET_KEY
    assert resolved.key == "C-2"
    assert resolved.revision == 1
    assert dict(resolved.fields) == {"label": "second-target", "rank": 1}
    assert is_issued_ref(resolved.ref)
    provenance = issued_provenance(resolved.ref)
    assert provenance is not None and provenance.scopes == (ROUTE_SCOPE,)


def test_hidden_and_absent_targets_share_one_coarse_denial(tmp_path: Path) -> None:
    env = DurableEnv(tmp_path)
    reader, _ = _reader(env)

    with pytest.raises(CodologyError) as absent:
        reader.read(DefinitionKey("route.missing", "1.0.0"), target=ROUTE_TARGET_KEY)
    revoke(env.fixture.authority, "query", ROUTE_TARGET_KEY.identity, "read")
    with pytest.raises(CodologyError) as hidden:
        reader.read(ROUTE_SOURCE_KEY, links=("children", "target"))

    assert (
        (absent.value.code, absent.value.phase)
        == (
            hidden.value.code,
            hidden.value.phase,
        )
        == (ErrorCode.DENIED, ErrorPhase.READ)
    )
    assert str(absent.value) == str(hidden.value)


def test_unconfigured_durable_modes_are_unsupported_before_any_record(
    tmp_path: Path,
) -> None:
    env = DurableEnv(tmp_path)
    tools = env.tools()
    reader = GovernedReader(tools, env.session.grants)

    assert reader.read(ROUTE_SOURCE_KEY, links=("children", "target")).count == 2
    with pytest.raises(CodologyError) as issue:
        reader.issue(ROUTE_SOURCE_KEY, operation_ref="surface-issue", links=("children", "target"))
    with pytest.raises(CodologyError) as resolve:
        reader.resolve_durable(ROUTE_TARGET_KEY, "not-a-locator")

    assert (
        (issue.value.code, issue.value.phase)
        == (
            resolve.value.code,
            resolve.value.phase,
        )
        == (ErrorCode.UNSUPPORTED, ErrorPhase.READ)
    )
    assert not reader.inspect().durable_issue
    assert not reader.inspect().durable_resolve


def test_stale_is_reported_only_while_the_target_remains_authorized(
    tmp_path: Path,
) -> None:
    env = DurableEnv(tmp_path)
    reader, _ = _reader(env, resolve=True)
    issued = reader.issue(
        ROUTE_SOURCE_KEY, operation_ref="surface-issue", links=("children", "target")
    )
    first = reader.resolve_durable(ROUTE_TARGET_KEY, issued.rows[0].locator)

    _advance_target(env.fixture.database, first.key, revision=2, label="advanced")
    with pytest.raises(CodologyError) as stale:
        reader.resolve_durable(ROUTE_TARGET_KEY, issued.rows[0].locator)
    assert (stale.value.code, stale.value.phase) == (ErrorCode.CONFLICT, ErrorPhase.READ)

    revoke(env.fixture.authority, "query", ROUTE_TARGET_KEY.identity, "read")
    with pytest.raises(CodologyError) as denied:
        reader.resolve_durable(ROUTE_TARGET_KEY, issued.rows[0].locator)
    assert (denied.value.code, denied.value.phase) == (ErrorCode.DENIED, ErrorPhase.READ)


def test_independent_host_lineages_issue_distinct_operations_for_one_row(
    tmp_path: Path,
) -> None:
    env = DurableEnv(tmp_path)
    first_tools = env.tools(issuer=env.issuer(lineage="surface-workflow-a"))
    second_tools = env.tools(issuer=env.issuer(lineage="surface-workflow-b"))
    first = GovernedReader(first_tools, env.session.grants)
    second = GovernedReader(second_tools, env.session.grants)

    first_locator = first.issue(
        ROUTE_SOURCE_KEY, operation_ref="surface-issue", links=("children", "target")
    ).rows[0]
    second_locator = second.issue(
        ROUTE_SOURCE_KEY, operation_ref="surface-issue", links=("children", "target")
    ).rows[0]

    assert first_locator.locator != second_locator.locator
    resolving = GovernedReader(
        env.tools(issuer=env.issuer(), resolver=env.resolver()), env.session.grants
    )
    first_row = resolving.resolve_durable(ROUTE_TARGET_KEY, first_locator.locator)
    second_row = resolving.resolve_durable(ROUTE_TARGET_KEY, second_locator.locator)
    assert first_row.key == second_row.key == "C-2"
    assert (
        dict(first_row.fields)
        == dict(second_row.fields)
        == {
            "label": "second-target",
            "rank": 1,
        }
    )


def test_malformed_requests_are_invalid_input_without_touching_authority(
    tmp_path: Path,
) -> None:
    env = DurableEnv(tmp_path)
    reader, _ = _reader(env)

    with pytest.raises(CodologyError) as both:
        reader.read(
            ROUTE_SOURCE_KEY,
            links=("children", "target"),
            target=ROUTE_TARGET_KEY,
        )
    with pytest.raises(CodologyError) as limit:
        reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), limit=0)

    assert both.value.code == limit.value.code == ErrorCode.INVALID_INPUT
    assert both.value.phase == limit.value.phase == ErrorPhase.READ


def test_retirement_blocks_governed_read_resolve_and_issue(tmp_path: Path) -> None:
    env = DurableEnv(tmp_path)
    reader, _ = _reader(env)
    before = reader.read(ROUTE_SOURCE_KEY, links=("children", "target"))
    retired_handle = next(
        row.handle for row in before.rows if row.key == "C-1" and row.handle is not None
    )

    env.fixture.key_registry.retire(
        KeyEntry(ROUTE_TARGET_KEY, ROUTE_TENANT, "C-1"), expected_revision=1
    )

    page = reader.read(ROUTE_SOURCE_KEY, links=("children", "target"))
    issued = reader.issue(
        ROUTE_SOURCE_KEY,
        operation_ref="active-target-after-retirement",
        links=("children", "target"),
    )
    with pytest.raises(CodologyError) as resolved:
        reader.resolve(ROUTE_TARGET_KEY, retired_handle)

    assert (resolved.value.code, resolved.value.phase) == (ErrorCode.DENIED, ErrorPhase.READ)
    assert [row.key for row in page.rows] == ["C-2"]
    assert page.count == 1
    assert len(issued.rows) == 1
    assert issued.count == 1
    with sqlite3.connect(env.fixture.database) as connection:
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ROUTE_TARGET_KEY.identity, ROUTE_TENANT, "C-1"),
        ).fetchone() == ("retired",)
        assert connection.execute(
            "SELECT count(*) FROM route_targets WHERE id = ?", ("C-1",)
        ).fetchone() == (1,)
    with sqlite3.connect(tmp_path / "locators.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 1


def test_retired_target_is_excluded_before_count_cursor_and_issue_pages(
    tmp_path: Path,
) -> None:
    env = DurableEnv(tmp_path)
    with sqlite3.connect(env.fixture.database) as connection:
        connection.execute(
            "INSERT INTO route_targets "
            "SELECT ?, tenant, scope, ?, ?, effective, version "
            "FROM route_targets WHERE id = ?",
            ("C-3", "third-target", 3, "C-2"),
        )
        connection.execute(
            "INSERT INTO route_middles VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("B-5", ROUTE_TENANT, ROUTE_SCOPE, "branch-five", 1, "A-1", "C-3"),
        )
        connection.commit()
    env.fixture.key_registry.issue(KeyEntry(ROUTE_MIDDLE_KEY, ROUTE_TENANT, "B-5"))
    env.fixture.key_registry.issue(KeyEntry(ROUTE_TARGET_KEY, ROUTE_TENANT, "C-3"))
    reader, _ = _reader(env)
    env.fixture.key_registry.retire(
        KeyEntry(ROUTE_TARGET_KEY, ROUTE_TENANT, "C-1"), expected_revision=1
    )

    first = reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), limit=1)
    second = reader.read(
        ROUTE_SOURCE_KEY,
        links=("children", "target"),
        limit=1,
        cursor=first.next_cursor,
    )
    discovered = reader.read(ROUTE_SOURCE_KEY, target=ROUTE_TARGET_KEY, limit=10)
    assert [row.key for row in first.rows] == ["C-2"]
    assert first.count == second.count == discovered.count == 2
    assert first.next_cursor is not None
    assert [row.key for row in second.rows] == ["C-3"]
    assert second.next_cursor is None
    assert [row.key for row in discovered.rows] == ["C-2", "C-3"]

    issued_first = reader.issue(
        ROUTE_SOURCE_KEY,
        operation_ref="active-page-one",
        links=("children", "target"),
        limit=1,
    )
    issued_second = reader.issue(
        ROUTE_SOURCE_KEY,
        operation_ref="active-page-two",
        links=("children", "target"),
        limit=1,
        cursor=issued_first.next_cursor,
    )
    assert len(issued_first.rows) == 1
    assert len(issued_second.rows) == 1
    assert issued_first.next_cursor is not None
    assert issued_second.next_cursor is None
    with sqlite3.connect(tmp_path / "locators.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 2
        before = connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0]

    env.fixture.key_registry.retire(
        KeyEntry(ROUTE_TARGET_KEY, ROUTE_TENANT, "C-2"), expected_revision=1
    )
    env.fixture.key_registry.retire(
        KeyEntry(ROUTE_TARGET_KEY, ROUTE_TENANT, "C-3"), expected_revision=1
    )
    empty_read = reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), limit=1, count=True)
    empty_issue = reader.issue(
        ROUTE_SOURCE_KEY,
        operation_ref="no-active-targets",
        links=("children", "target"),
        limit=1,
        count=True,
    )
    assert empty_read.rows == empty_issue.rows == ()
    assert empty_read.count == empty_issue.count == 0
    assert empty_read.next_cursor is empty_issue.next_cursor is None
    with sqlite3.connect(tmp_path / "locators.sqlite3") as connection:
        assert (
            connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0]
            == before
        )
    with sqlite3.connect(env.fixture.database) as connection:
        assert connection.execute(
            "SELECT state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ROUTE_TARGET_KEY.identity, ROUTE_TENANT, "C-1"),
        ).fetchone() == ("retired",)

    with sqlite3.connect(env.fixture.database) as connection:
        assert connection.execute(
            "SELECT canonical_key, state FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? ORDER BY canonical_key",
            (ROUTE_TARGET_KEY.identity, ROUTE_TENANT),
        ).fetchall() == [("C-1", "retired"), ("C-2", "retired"), ("C-3", "retired")]
        connection.execute(
            "DELETE FROM codology_host_key_registry "
            "WHERE definition_identity = ? AND tenant = ? AND canonical_key = ?",
            (ROUTE_TARGET_KEY.identity, ROUTE_TENANT, "C-3"),
        )
        connection.commit()
    with pytest.raises(CodologyError) as unproven_read:
        reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), limit=1)
    with pytest.raises(CodologyError) as unproven_issue:
        reader.issue(
            ROUTE_SOURCE_KEY,
            operation_ref="unproven-lifecycle",
            links=("children", "target"),
            limit=1,
        )
    assert (unproven_read.value.code, unproven_read.value.phase) == (
        ErrorCode.DENIED,
        ErrorPhase.READ,
    )
    assert (unproven_issue.value.code, unproven_issue.value.phase) == (
        ErrorCode.DENIED,
        ErrorPhase.READ,
    )
    with sqlite3.connect(tmp_path / "locators.sqlite3") as connection:
        assert (
            connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0]
            == before
        )


def test_same_operation_retry_reuses_locators_and_a_new_operation_mints_more(
    tmp_path: Path,
) -> None:
    env = DurableEnv(tmp_path)
    reader, _ = _reader(env)

    first = reader.issue(
        ROUTE_SOURCE_KEY, operation_ref="workflow-issue", links=("children", "target")
    )
    retry = reader.issue(
        ROUTE_SOURCE_KEY, operation_ref="workflow-issue", links=("children", "target")
    )
    second = reader.issue(
        ROUTE_SOURCE_KEY, operation_ref="workflow-issue-2", links=("children", "target")
    )

    first_locators = [row.locator for row in first.rows]
    assert [row.locator for row in retry.rows] == first_locators
    assert set(row.locator for row in second.rows).isdisjoint(first_locators)
    with sqlite3.connect(tmp_path / "locators.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 4


def test_ambiguous_issuance_requires_reconciliation_before_any_reissue(
    tmp_path: Path,
) -> None:
    env = DurableEnv(tmp_path)

    class LostConfirmation:
        def __init__(self, delegate: SQLiteDurableLocatorStore) -> None:
            self.delegate = delegate
            self.lost = False

        def __getattr__(self, name: str) -> object:
            return getattr(self.delegate, name)

        def confirm_issuance(self, entries: object) -> None:
            if not self.lost:
                self.lost = True
                raise DurableLocatorError("issuance acknowledgement lost")
            return self.delegate.confirm_issuance(entries)  # type: ignore[arg-type]

    env.store = LostConfirmation(env.store)  # type: ignore[assignment]
    reader, _ = _reader(env, resolve=True)

    with pytest.raises(CodologyError) as first:
        reader.issue(ROUTE_SOURCE_KEY, operation_ref="workflow-issue", links=("children", "target"))
    assert (first.value.code, first.value.phase) == (
        ErrorCode.OUTCOME_UNKNOWN,
        ErrorPhase.READ,
    )

    restarted_store = SQLiteDurableLocatorStore(
        tmp_path / "locators.sqlite3", namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    )
    restarted_store.initialize()
    restarted_issuer = HostDurableLocatorIssuer(
        restarted_store,
        env.trust,
        namespace_id=NAMESPACE,
        issuer_credential=ISSUER_CREDENTIAL,
        host_namespace=HOST_NAMESPACE,
        lineage="surface-workflow",
        pin_reference=PIN,
        clock=lambda: NOW,
    )
    restarted_reader = GovernedReader(
        env.tools(issuer=restarted_issuer, resolver=env.resolver()), env.session.grants
    )

    pending = restarted_issuer.pending_operations()
    assert len(pending) == 2
    with pytest.raises(CodologyError) as blocked:
        restarted_reader.issue(
            ROUTE_SOURCE_KEY, operation_ref="independent-issue", links=("children", "target")
        )
    assert blocked.value.code == ErrorCode.OUTCOME_UNKNOWN

    confirmed = [restarted_issuer.reconcile(operation_id) for operation_id in pending]
    assert all(locator is not None for locator in confirmed)
    assert restarted_issuer.pending_operations() == ()
    first_locator = confirmed[0]
    assert first_locator is not None
    resolved = restarted_reader.resolve_durable(ROUTE_TARGET_KEY, first_locator)
    assert resolved.key == "C-2"

    issued = restarted_reader.issue(
        ROUTE_SOURCE_KEY, operation_ref="independent-issue", links=("children", "target")
    )
    assert set(row.locator for row in issued.rows).isdisjoint(
        locator for locator in confirmed if locator is not None
    )
    with sqlite3.connect(tmp_path / "locators.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 4


def test_read_and_issue_without_a_count_report_none(tmp_path: Path) -> None:
    env = DurableEnv(tmp_path)
    reader, _ = _reader(env)

    page = reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), count=False)
    issued = reader.issue(
        ROUTE_SOURCE_KEY,
        operation_ref="no-count-issue",
        links=("children", "target"),
        count=False,
    )
    counted = reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), count=True)

    assert [row.key for row in page.rows] == ["C-2", "C-1"]
    assert page.count is None
    assert len(issued.rows) == 2
    assert issued.count is None
    assert counted.count == 2
    with sqlite3.connect(tmp_path / "locators.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 2


def test_dangling_reference_still_refuses_after_retirement_filter(tmp_path: Path) -> None:
    env = DurableEnv(tmp_path)
    reader, _ = _reader(env)
    env.fixture.key_registry.retire(
        KeyEntry(ROUTE_TARGET_KEY, ROUTE_TENANT, "C-1"), expected_revision=1
    )

    page = reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), limit=1)
    assert [row.key for row in page.rows] == ["C-2"]
    # Model pre-existing corruption independently of host purge: bypass SQLite
    # foreign-key enforcement to create the dangling target under observation.
    with sqlite3.connect(env.fixture.database) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute(
            "DELETE FROM route_targets WHERE tenant = ? AND id = ?",
            (ROUTE_TENANT, "C-1"),
        )
        connection.commit()
    with pytest.raises(CodologyError) as dangling:
        reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), limit=10)
    assert (dangling.value.code, dangling.value.phase) == (ErrorCode.DENIED, ErrorPhase.READ)

    with sqlite3.connect(env.fixture.database) as connection:
        connection.execute(
            "UPDATE route_middles SET target_id = NULL WHERE target_id = ?", ("C-1",)
        )
        connection.commit()
    recovered = reader.read(ROUTE_SOURCE_KEY, links=("children", "target"), limit=10)
    assert [row.key for row in recovered.rows] == ["C-2"]
    assert recovered.count == 1


def test_confirmation_and_marker_write_failure_stays_blocked_after_restart(
    tmp_path: Path,
) -> None:
    env = DurableEnv(tmp_path)

    class LostConfirmationAndMarker:
        def __init__(self, delegate: SQLiteDurableLocatorStore) -> None:
            self.delegate = delegate

        def __getattr__(self, name: str) -> object:
            return getattr(self.delegate, name)

        def confirm_issuance(self, entries: object) -> None:
            raise DurableLocatorError("issuance acknowledgement lost")

        def mark_ambiguous(self, entries: object) -> None:
            raise DurableLocatorError("marker write unavailable")

    env.store = LostConfirmationAndMarker(env.store)  # type: ignore[assignment]
    first_reader, _ = _reader(env)
    with pytest.raises(CodologyError) as first:
        first_reader.issue(
            ROUTE_SOURCE_KEY, operation_ref="workflow-issue", links=("children", "target")
        )
    assert (first.value.code, first.value.phase) == (
        ErrorCode.OUTCOME_UNKNOWN,
        ErrorPhase.READ,
    )

    restarted_store = SQLiteDurableLocatorStore(
        tmp_path / "locators.sqlite3", namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    )
    restarted_store.initialize()
    restarted_issuer = HostDurableLocatorIssuer(
        restarted_store,
        env.trust,
        namespace_id=NAMESPACE,
        issuer_credential=ISSUER_CREDENTIAL,
        host_namespace=HOST_NAMESPACE,
        lineage="surface-workflow",
        pin_reference=PIN,
        clock=lambda: NOW,
    )
    restarted_reader = GovernedReader(env.tools(issuer=restarted_issuer), env.session.grants)

    pending = restarted_store.pending_operations(namespace_id=NAMESPACE)
    assert len(pending) == 2
    assert restarted_issuer.pending_operations() == pending
    with pytest.raises(CodologyError) as blocked:
        restarted_reader.issue(
            ROUTE_SOURCE_KEY, operation_ref="independent-issue", links=("children", "target")
        )
    assert blocked.value.code == ErrorCode.OUTCOME_UNKNOWN
    with sqlite3.connect(tmp_path / "locators.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 2

    confirmed = [restarted_issuer.reconcile(operation_id) for operation_id in pending]
    assert all(locator is not None for locator in confirmed)
    assert restarted_issuer.pending_operations() == ()
    issued = restarted_reader.issue(
        ROUTE_SOURCE_KEY, operation_ref="independent-issue", links=("children", "target")
    )
    assert set(row.locator for row in issued.rows).isdisjoint(
        locator for locator in confirmed if locator is not None
    )
    with sqlite3.connect(tmp_path / "locators.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM durable_locator_record").fetchone()[0] == 4
