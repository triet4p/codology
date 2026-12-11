"""Observer checks for the host audit-export gate on a bound session.

Facts are seeded through the real SQLite audit recorder and every outcome
is judged through tool replies plus an independent read-only observer over
the business database file -- never through the gate under test.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology import DefinitionKey
from codology.actions.audit import AuditChange, AuditFact, AuditFactsPage, new_audit_fact
from codology.adapters.sqlite.audit import SqliteAuditRecorder
from codology.host.audit_export import (
    AUDIT_EXPORT_TOOL_NAME,
    AuditExportContract,
    HostAuditExportToolset,
)
from codology.host.audit_read import AUDIT_READ_TOOL_NAME, AuditReadContract, HostAuditReadToolset
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import AUDIT_OPERATION, HostPolicyAuthority
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.rpc import HostToolCall, ToolReply
from examples.conditional_approval import wiring as conditional_wiring
from examples.conditional_approval.host_acceptance_support import (
    SCOPE as CONDITIONAL_SCOPE,
)
from examples.conditional_approval.host_acceptance_support import (
    TENANT as CONDITIONAL_TENANT,
)
from examples.conditional_approval.host_acceptance_support import (
    handle_keys as conditional_handles,
)
from examples.conditional_approval.host_acceptance_support import (
    invoke_host as conditional_invoke,
)
from examples.conditional_approval.host_acceptance_support import (
    make_fixture as conditional_fixture,
)
from examples.conditional_approval.host_acceptance_support import (
    make_requester as conditional_requester,
)

CHILD = "child-audit-export-1"
CHANNEL = "pipe-audit-export-1"
TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SCOPE = "scope-a"
OTHER_SCOPE = "scope-b"
DEF = DefinitionKey("library.return_loan", "1.0.0")
OTHER_DEF = DefinitionKey("library.lend_book", "1.0.0")
EXPORTER = "audit-exporter-a"
BOTH = "audit-both-a"
READER_ONLY = "audit-reader-only"
BUSINESS = "business-only"
WRONG_SCOPE = "audit-wrong-scope"
TENANT_B_EXPORTER = "audit-exporter-b"
CANARY = "canary-secret-value"
OCCURRED = "2026-12-09T00:00:00Z"

_FACT_KEYS = {
    "event_id",
    "occurred_at",
    "actor_ref",
    "tenant_id",
    "scopes",
    "operation_kind",
    "definition_identity",
    "definition_version",
    "decision_class",
    "outcome_class",
    "policy_revision",
    "correlation_id",
    "changes",
    "supersedes_event_id",
}


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-audit-export" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def provision(root: Path) -> tuple[AuthorityStore, Path, Path, SqliteAuditRecorder]:
    authority_path = root / "authority.sqlite3"
    business = root / "business.sqlite3"
    authority = AuthorityStore(authority_path)
    authority.initialize()
    for tenant, label in ((TENANT_A, "Tenant A"), (TENANT_B, "Tenant B")):
        authority.create_tenant(tenant, label, actor="operator")
    for subject, tenant in (
        (EXPORTER, TENANT_A),
        (BOTH, TENANT_A),
        (READER_ONLY, TENANT_A),
        (BUSINESS, TENANT_A),
        (WRONG_SCOPE, TENANT_A),
        (TENANT_B_EXPORTER, TENANT_B),
    ):
        authority.create_account(
            subject, f"{subject}@example.test", actor="operator", credential_hash="hash"
        )
        authority.add_membership(subject, tenant, actor="operator")
    authority.grant_permission(
        EXPORTER, TENANT_A, AUDIT_OPERATION, DEF.identity, "export", SCOPE, actor="operator"
    )
    authority.grant_permission(
        BOTH, TENANT_A, AUDIT_OPERATION, DEF.identity, "read", SCOPE, actor="operator"
    )
    authority.grant_permission(
        BOTH, TENANT_A, AUDIT_OPERATION, DEF.identity, "export", SCOPE, actor="operator"
    )
    authority.grant_permission(
        READER_ONLY, TENANT_A, AUDIT_OPERATION, DEF.identity, "read", SCOPE, actor="operator"
    )
    authority.grant_permission(
        WRONG_SCOPE,
        TENANT_A,
        AUDIT_OPERATION,
        DEF.identity,
        "export",
        OTHER_SCOPE,
        actor="operator",
    )
    authority.grant_permission(
        TENANT_B_EXPORTER,
        TENANT_B,
        AUDIT_OPERATION,
        DEF.identity,
        "export",
        SCOPE,
        actor="operator",
    )
    for operation, action in (("invoke", "return"), ("record", "return"), ("query", "read")):
        authority.grant_permission(
            BUSINESS, TENANT_A, operation, DEF.identity, action, SCOPE, actor="operator"
        )
    recorder = SqliteAuditRecorder(business)
    with sqlite3.connect(business) as connection:
        connection.execute("CREATE TABLE canary_notes (note TEXT NOT NULL)")
        connection.execute("INSERT INTO canary_notes VALUES (?)", (CANARY,))
    return authority, authority_path, business, recorder


def seed(
    recorder: SqliteAuditRecorder,
    *,
    actor: str = "requester-a",
    tenant: str = TENANT_A,
    scopes: tuple[str, ...] = (SCOPE,),
    definition: DefinitionKey = DEF,
    correlation: str,
    decision: str = "ALLOW",
    outcome: str = "COMMITTED",
    changes: tuple[AuditChange, ...] = (),
    occurred_at: str = OCCURRED,
) -> AuditFact:
    fact = new_audit_fact(
        actor_ref=actor,
        tenant_id=tenant,
        scopes=scopes,
        operation_kind="action_invoke",
        definition=definition,
        decision_class=cast(object, decision),  # type: ignore[arg-type]
        outcome_class=cast(object, outcome),  # type: ignore[arg-type]
        correlation_id=correlation,
        policy_revision="1",
        changes=changes,
        occurred_at=occurred_at,
    )
    recorder.record_attempt(fact)
    return fact


class PagingReader:
    """Reader seam that can shrink pages and fire a callback after a call."""

    def __init__(
        self,
        inner: SqliteAuditRecorder,
        *,
        force_limit: int | None = None,
        revoke_after_calls: int | None = None,
        revoke_when_exhausted: bool = False,
        on_revoke: Callable[[], None] | None = None,
    ) -> None:
        self._inner = inner
        self._force_limit = force_limit
        self._revoke_after_calls = revoke_after_calls
        self._revoke_when_exhausted = revoke_when_exhausted
        self._on_revoke = on_revoke
        self.calls = 0

    def read_facts(
        self,
        *,
        tenant_id: str,
        definition_identity: str,
        definition_version: str,
        scopes: Sequence[str],
        correlation_id: str | None,
        after_rowid: int,
        limit: int,
    ) -> AuditFactsPage:
        self.calls += 1
        page = self._inner.read_facts(
            tenant_id=tenant_id,
            definition_identity=definition_identity,
            definition_version=definition_version,
            scopes=scopes,
            correlation_id=correlation_id,
            after_rowid=after_rowid,
            limit=self._force_limit if self._force_limit is not None else limit,
        )
        if self._on_revoke is not None and (
            self.calls == self._revoke_after_calls
            or (self._revoke_when_exhausted and page.next_after is None)
        ):
            self._on_revoke()
        return page


@dataclass(slots=True)
class Bound:
    registry: SessionRegistry
    ticket: HostSession
    policy: HostPolicyAuthority
    toolset: HostAuditExportToolset
    business: Path
    read_toolset: HostAuditReadToolset | None = field(default=None)

    def grants(self) -> SessionGrantSet:
        return self.registry.authorize(self.ticket, child=CHILD, channel=CHANNEL)

    def export(
        self,
        *,
        correlation: str | None = None,
        occurred_from: str | None = None,
        occurred_to: str | None = None,
        grants: SessionGrantSet | None = None,
        **extra: object,
    ) -> ToolReply:
        arguments: dict[str, object] = dict(extra)
        if correlation is not None:
            arguments["correlation_id"] = correlation
        if occurred_from is not None:
            arguments["occurred_from"] = occurred_from
        if occurred_to is not None:
            arguments["occurred_to"] = occurred_to
        return self.toolset.dispatch(
            HostToolCall("call-export", "toolu-export", AUDIT_EXPORT_TOOL_NAME, arguments),
            grants if grants is not None else self.grants(),
        )

    def read_page(self, *, limit: int) -> ToolReply:
        assert self.read_toolset is not None
        return self.read_toolset.dispatch(
            HostToolCall("call-read", "toolu-read", AUDIT_READ_TOOL_NAME, {"limit": limit}),
            self.grants(),
        )


def bind(
    authority: AuthorityStore,
    business: Path,
    recorder: SqliteAuditRecorder,
    subject: str,
    tenant: str,
    *,
    clock: Callable[[], float] | None = None,
    definition: DefinitionKey = DEF,
    scopes: tuple[str, ...] = (SCOPE,),
    reader: object | None = None,
    audit_recorder: object | None = None,
    max_facts: int = 500,
    max_window_seconds: int = 2_592_000,
    with_reader: bool = False,
) -> Bound:
    registry = (
        SessionRegistry(authority, clock=clock) if clock is not None else SessionRegistry(authority)
    )
    ticket = registry.open(LoginIdentity(subject, 1), tenant=tenant, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    effective_reader = reader if reader is not None else recorder
    effective_recorder = audit_recorder if audit_recorder is not None else recorder
    contract = AuditExportContract(
        definition=definition,
        scopes=scopes,
        reader=cast(object, effective_reader),  # type: ignore[arg-type]
        audit_recorder=cast(object, effective_recorder),  # type: ignore[arg-type]
        max_facts=max_facts,
        max_window_seconds=max_window_seconds,
    )
    toolset = HostAuditExportToolset(contract)
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    bound = Bound(registry, ticket, policy, toolset, business)
    if with_reader:
        read_toolset = HostAuditReadToolset(
            AuditReadContract(
                definition=definition,
                scopes=scopes,
                reader=cast(object, effective_reader),  # type: ignore[arg-type]
                audit_recorder=cast(object, effective_recorder),  # type: ignore[arg-type]
            )
        )
        read_toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
        bound.read_toolset = read_toolset
    return bound


def body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def refused(reply: ToolReply) -> None:
    assert reply.is_error is True
    assert reply.texts == ("audit export refused",)


def facts_of(reply: ToolReply) -> list[dict[str, object]]:
    payload = body(reply)
    assert set(payload) == {"status", "export_id", "facts"}
    assert payload["status"] == "OK"
    facts = cast(list[dict[str, object]], payload["facts"])
    for fact in facts:
        assert set(fact) == _FACT_KEYS
    return facts


def audit_rows(business: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(business) as connection:
        return connection.execute(
            "SELECT rowid, event_id, actor_ref, tenant_id, operation_kind,"
            " definition_identity, decision_class, outcome_class, correlation_id"
            " FROM business_audit ORDER BY rowid"
        ).fetchall()


def export_traces(business: Path, *, actor: str | None = None) -> list[tuple[object, ...]]:
    return [
        row
        for row in audit_rows(business)
        if row[4] == "audit_export" and (actor is None or row[2] == actor)
    ]


def denied_exports(business: Path, actor: str) -> list[tuple[object, ...]]:
    return [
        row
        for row in export_traces(business, actor=actor)
        if row[6] == "DENIED" and row[7] == "DENIED"
    ]


def canary_rows(business: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(business) as connection:
        return connection.execute("SELECT note FROM canary_notes").fetchall()


def test_authorized_exporter_exports_only_visible_allowlisted_facts(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    committed = seed(
        recorder,
        correlation="exec-visible-1",
        changes=(AuditChange("library.loan", "LOAN-1", 2),),
    )
    seed(recorder, correlation="exec-visible-2", decision="DENIED", outcome="DENIED")
    seed(
        recorder,
        tenant=TENANT_B,
        correlation="exec-visible-1",
        changes=(AuditChange("library.loan", CANARY, 9),),
    )
    seed(recorder, definition=OTHER_DEF, correlation="exec-visible-3")
    seed(recorder, scopes=(OTHER_SCOPE,), correlation="exec-visible-4")
    seed(recorder, scopes=(SCOPE, OTHER_SCOPE), correlation="exec-visible-5")
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A)

    reply = exporter.export(correlation="exec-visible-1")
    listed = facts_of(reply)
    assert [fact["event_id"] for fact in listed] == [committed.event_id]
    assert listed[0]["changes"] == [{"resource": "library.loan", "key": "LOAN-1", "version": 2}]
    assert CANARY not in reply.texts[0]
    assert "count" not in body(reply)

    export_id = body(reply)["export_id"]
    traces = [row for row in export_traces(business, actor=EXPORTER) if row[8] == export_id]
    assert [(row[6], row[7]) for row in traces] == [("ALLOW", "STARTED"), ("ALLOW", "COMPLETED")]
    assert int(cast(int, traces[0][0])) < int(cast(int, traces[1][0]))
    assert denied_exports(business, EXPORTER) == []
    assert canary_rows(business) == [(CANARY,)]


def test_list_export_applies_host_window_and_excludes_own_started_fact(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-window-early", occurred_at="2026-12-08T00:00:00Z")
    morning = seed(recorder, correlation="exec-window-morning")
    evening = seed(recorder, correlation="exec-window-evening", occurred_at=OCCURRED)
    seed(recorder, correlation="exec-window-late", occurred_at="2026-12-10T00:00:00Z")
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A)

    listed = facts_of(
        exporter.export(occurred_from="2026-12-09T00:00:00Z", occurred_to="2026-12-09T23:59:59Z")
    )
    assert [fact["event_id"] for fact in listed] == [morning.event_id, evening.event_id]

    exact = facts_of(exporter.export(occurred_from=OCCURRED, occurred_to=OCCURRED))
    assert [fact["event_id"] for fact in exact] == [morning.event_id, evening.event_id]
    assert all(fact["operation_kind"] != "audit_export" for fact in listed)


def test_read_only_and_business_only_callers_cannot_export(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-readonly-1")
    reader_only = bind(authority, business, recorder, READER_ONLY, TENANT_A)
    business_only = bind(authority, business, recorder, BUSINESS, TENANT_A)

    refused(reader_only.export(correlation="exec-readonly-1"))
    refused(business_only.export(correlation="exec-readonly-1"))

    for actor in (READER_ONLY, BUSINESS):
        denied = denied_exports(business, actor)
        assert len(denied) == 1
        assert str(denied[0][8]) != "exec-readonly-1"
        assert [row for row in export_traces(business, actor=actor) if row[7] == "STARTED"] == []
    assert canary_rows(business) == [(CANARY,)]


def test_audit_read_cursor_does_not_authorize_export(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    first = seed(recorder, correlation="exec-cursor-1")
    seed(recorder, correlation="exec-cursor-2")
    both = bind(authority, business, recorder, BOTH, TENANT_A, with_reader=True)

    page = both.read_page(limit=1)
    assert page.is_error is False
    cursor = cast(str, body(page)["next_cursor"])
    assert cursor

    refused(both.export(correlation="exec-cursor-1", cursor=cursor))
    assert len(denied_exports(business, BOTH)) == 1
    assert [row for row in export_traces(business, actor=BOTH) if row[7] == "STARTED"] == []

    listed = facts_of(both.export(correlation="exec-cursor-1"))
    assert [fact["event_id"] for fact in listed] == [first.event_id]


def test_wrong_scope_and_wrong_definition_exporters_are_refused(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-scope-1")

    wrong_scope = bind(authority, business, recorder, WRONG_SCOPE, TENANT_A)
    refused(wrong_scope.export(correlation="exec-scope-1"))

    other_definition = bind(authority, business, recorder, EXPORTER, TENANT_A, definition=OTHER_DEF)
    refused(other_definition.export(correlation="exec-scope-1"))
    assert len(denied_exports(business, EXPORTER)) == 1
    assert [row for row in export_traces(business) if row[7] in ("STARTED", "COMPLETED")] == []


def test_revoked_export_grant_is_refused_before_started_fact(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-revoked-1")
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A)
    authority.revoke_permission(
        EXPORTER, TENANT_A, AUDIT_OPERATION, DEF.identity, "export", SCOPE, actor="operator"
    )

    refused(exporter.export(correlation="exec-revoked-1"))
    assert len(denied_exports(business, EXPORTER)) == 1
    assert export_traces(business, actor=EXPORTER) == denied_exports(business, EXPORTER)


def test_revocation_on_scan_continuation_releases_no_facts(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    for index in range(3):
        seed(recorder, correlation=f"exec-cont-{index}")

    def revoke() -> None:
        authority.revoke_permission(
            EXPORTER, TENANT_A, AUDIT_OPERATION, DEF.identity, "export", SCOPE, actor="operator"
        )

    paging = PagingReader(recorder, force_limit=1, revoke_after_calls=1, on_revoke=revoke)
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A, reader=paging)

    refused(
        exporter.export(occurred_from="2026-12-09T00:00:00Z", occurred_to="2026-12-09T01:00:00Z")
    )
    assert paging.calls == 1
    traces = export_traces(business, actor=EXPORTER)
    assert [(row[6], row[7]) for row in traces] == [("ALLOW", "STARTED"), ("DENIED", "FAILED")]


def test_revocation_before_disclosure_releases_no_facts(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-before-disclosure-1")

    def revoke() -> None:
        authority.revoke_permission(
            EXPORTER, TENANT_A, AUDIT_OPERATION, DEF.identity, "export", SCOPE, actor="operator"
        )

    paging = PagingReader(recorder, revoke_when_exhausted=True, on_revoke=revoke)
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A, reader=paging)

    refused(exporter.export(correlation="exec-before-disclosure-1"))
    traces = export_traces(business, actor=EXPORTER)
    assert [(row[6], row[7]) for row in traces] == [("ALLOW", "STARTED"), ("DENIED", "FAILED")]


def test_over_cap_and_oversized_window_are_refused_without_facts(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    for index in range(3):
        seed(recorder, correlation=f"exec-cap-{index}")
    exporter = bind(
        authority,
        business,
        recorder,
        EXPORTER,
        TENANT_A,
        max_facts=2,
        max_window_seconds=3600,
    )

    refused(
        exporter.export(occurred_from="2026-12-09T00:00:00Z", occurred_to="2026-12-09T01:00:00Z")
    )
    traces = export_traces(business, actor=EXPORTER)
    assert [(row[6], row[7]) for row in traces] == [("ALLOW", "STARTED"), ("UNAVAILABLE", "FAILED")]

    refused(
        exporter.export(occurred_from="2026-12-09T00:00:00Z", occurred_to="2026-12-09T02:00:00Z")
    )
    assert len(denied_exports(business, EXPORTER)) == 1
    assert len([row for row in export_traces(business, actor=EXPORTER) if row[7] == "STARTED"]) == 1


def test_corrupt_candidate_row_aborts_export_without_partial_facts(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    fact = seed(recorder, correlation="exec-corrupt-1")
    with sqlite3.connect(business) as connection:
        connection.execute(
            "UPDATE business_audit SET changes_json = 'not-json' WHERE event_id = ?",
            (fact.event_id,),
        )
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A)

    refused(exporter.export(correlation="exec-corrupt-1"))
    traces = export_traces(business, actor=EXPORTER)
    assert [(row[6], row[7]) for row in traces] == [("ALLOW", "STARTED"), ("UNAVAILABLE", "FAILED")]
    assert canary_rows(business) == [(CANARY,)]


def test_hidden_and_absent_correlations_export_same_empty_set(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, tenant=TENANT_B, correlation="exec-hidden-b")
    seed(recorder, definition=OTHER_DEF, correlation="exec-hidden-def")
    seed(recorder, scopes=(OTHER_SCOPE,), correlation="exec-hidden-scope")
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A)

    def empty(correlation: str) -> dict[str, object]:
        payload = body(exporter.export(correlation=correlation))
        assert payload["status"] == "OK"
        assert payload["facts"] == []
        return {key: value for key, value in payload.items() if key != "export_id"}

    absent = empty("exec-absent-000")
    for hidden in ("exec-hidden-b", "exec-hidden-def", "exec-hidden-scope"):
        assert empty(hidden) == absent


def test_unavailable_recorder_refuses_before_any_disclosure(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-store-1")
    broken_path = root / "broken.sqlite3"
    broken_recorder = SqliteAuditRecorder(broken_path)
    broken_path.unlink()
    broken_path.mkdir()
    exporter = bind(
        authority,
        business,
        recorder,
        EXPORTER,
        TENANT_A,
        reader=recorder,
        audit_recorder=broken_recorder,
    )
    before = audit_rows(business)

    refused(exporter.export(correlation="exec-store-1"))
    assert audit_rows(business) == before


def test_unavailable_reader_after_started_records_failed_final(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-readerdown-1")
    broken_path = root / "broken-reader.sqlite3"
    broken_recorder = SqliteAuditRecorder(broken_path)
    broken_path.unlink()
    broken_path.mkdir()
    exporter = bind(
        authority,
        business,
        recorder,
        EXPORTER,
        TENANT_A,
        reader=broken_recorder,
        audit_recorder=recorder,
    )

    refused(exporter.export(correlation="exec-readerdown-1"))
    traces = export_traces(business, actor=EXPORTER)
    assert [(row[6], row[7]) for row in traces] == [("ALLOW", "STARTED"), ("UNAVAILABLE", "FAILED")]


def test_self_declared_and_malformed_arguments_are_refused(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-args-1")
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A)

    attempts = [
        exporter.export(correlation="exec-args-1", tenant_id=TENANT_A),
        exporter.export(correlation="exec-args-1", scope=SCOPE),
        exporter.export(correlation="exec-args-1", definition=DEF.identity),
        exporter.export(correlation="exec-args-1", limit=1),
        exporter.export(occurred_from="2026-12-09T00:00:00Z"),
        exporter.export(occurred_from="2026-12-09T02:00:00Z", occurred_to="2026-12-09T01:00:00Z"),
        exporter.export(occurred_from="not-a-time", occurred_to="2026-12-09T01:00:00Z"),
        exporter.export(occurred_from="2026-12-09T00:00:00", occurred_to="2026-12-09T01:00:00Z"),
        exporter.export(correlation=cast(str, cast(object, 123))),
        exporter.export(),
        exporter.toolset.dispatch(
            HostToolCall("call-x", "toolu-x", "not_the_export_tool", {}),
            exporter.grants(),
        ),
    ]
    for reply in attempts:
        refused(reply)
    assert len(denied_exports(business, EXPORTER)) == len(attempts)
    assert [row for row in export_traces(business, actor=EXPORTER) if row[7] == "STARTED"] == []


def test_expired_session_is_refused_without_disclosure(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-expired-1")
    now = [1000.0]
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A, clock=lambda: now[0])
    grants = exporter.grants()
    now[0] += 901.0

    refused(exporter.export(correlation="exec-expired-1", grants=grants))
    assert [row for row in export_traces(business, actor=EXPORTER) if row[7] == "STARTED"] == []


def test_unavailable_authority_is_refused_without_disclosure(root: Path) -> None:
    authority, authority_path, business, recorder = provision(root)
    seed(recorder, correlation="exec-unavailable-1")
    exporter = bind(authority, business, recorder, EXPORTER, TENANT_A)
    grants = exporter.grants()
    authority_path.unlink()

    refused(exporter.export(correlation="exec-unavailable-1", grants=grants))
    assert [row for row in export_traces(business, actor=EXPORTER) if row[7] == "STARTED"] == []
    assert len(denied_exports(business, EXPORTER)) == 1


def test_gate_exports_fact_recorded_by_real_invoke(root: Path) -> None:
    fixture = conditional_fixture(root, "real-invoke", amount=99_999, layout="standard")
    host = conditional_requester(fixture)
    try:
        order_handle, budget_handle = conditional_handles(host)
        invoked = conditional_invoke(host, order_handle, budget_handle, "req-audit-export-real")
        execution_id = cast(str, invoked["execution_id"])

        authority = AuthorityStore(fixture.authority_path)
        authority.create_account(
            "real-exporter",
            "real-exporter@example.test",
            actor="acceptance-operator",
            credential_hash="hash",
        )
        authority.add_membership("real-exporter", CONDITIONAL_TENANT, actor="acceptance-operator")
        authority.grant_permission(
            "real-exporter",
            CONDITIONAL_TENANT,
            AUDIT_OPERATION,
            conditional_wiring.ROOT_KEY.identity,
            "export",
            CONDITIONAL_SCOPE,
            actor="acceptance-operator",
        )
        recorder = SqliteAuditRecorder(fixture.business)
        exporter = bind(
            authority,
            fixture.business,
            recorder,
            "real-exporter",
            CONDITIONAL_TENANT,
            definition=conditional_wiring.ROOT_KEY,
            scopes=(CONDITIONAL_SCOPE,),
        )

        facts = facts_of(exporter.export(correlation=execution_id))
        assert len(facts) == 1
        fact = facts[0]
        assert fact["tenant_id"] == CONDITIONAL_TENANT
        assert fact["scopes"] == [CONDITIONAL_SCOPE]
        assert fact["definition_identity"] == conditional_wiring.ROOT_KEY.identity
        assert fact["definition_version"] == conditional_wiring.ROOT_KEY.version
        assert fact["correlation_id"] == execution_id
        assert fact["outcome_class"] in ("COMMITTED", "AWAITING_APPROVAL")
        with sqlite3.connect(fixture.business) as connection:
            ledger = connection.execute(
                "SELECT execution_id, status FROM request_ledger WHERE execution_id = ?",
                (execution_id,),
            ).fetchall()
        assert ledger == [(execution_id, fact["outcome_class"])]
        traces = export_traces(fixture.business, actor="real-exporter")
        assert [(row[6], row[7]) for row in traces] == [
            ("ALLOW", "STARTED"),
            ("ALLOW", "COMPLETED"),
        ]
    finally:
        host.close()
