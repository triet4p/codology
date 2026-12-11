"""Observer checks for the host audit-read gate on a bound session.

Facts are seeded through the real SQLite audit recorder and every outcome
is judged through tool replies plus an independent read-only observer over
the business database file — never through the gate under test.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from codology import DefinitionKey
from codology.actions.audit import AuditChange, AuditFact, new_audit_fact
from codology.adapters.sqlite.audit import SqliteAuditRecorder
from codology.host.audit_read import AUDIT_READ_TOOL_NAME, AuditReadContract, HostAuditReadToolset
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import (
    AUDIT_OPERATION,
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
)
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.rpc import HostToolCall, ToolReply
from examples.conditional_approval import wiring as conditional_wiring
from examples.conditional_approval.host_acceptance_support import (
    REQUESTER as CONDITIONAL_REQUESTER,
)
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

CHILD = "child-audit-read-1"
CHANNEL = "pipe-audit-read-1"
TENANT_A = "tenant-a"
TENANT_B = "tenant-b"
SCOPE = "scope-a"
OTHER_SCOPE = "scope-b"
DEF = DefinitionKey("library.return_loan", "1.0.0")
OTHER_DEF = DefinitionKey("library.lend_book", "1.0.0")
AUDITOR = "audit-reader-a"
AUDITOR_2 = "audit-reader-a2"
BUSINESS = "business-only"
WRONG_SCOPE = "audit-wrong-scope"
TENANT_B_AUDITOR = "audit-reader-b"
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
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-audit-read" / uuid4().hex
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
        (AUDITOR, TENANT_A),
        (AUDITOR_2, TENANT_A),
        (BUSINESS, TENANT_A),
        (WRONG_SCOPE, TENANT_A),
        (TENANT_B_AUDITOR, TENANT_B),
    ):
        authority.create_account(
            subject, f"{subject}@example.test", actor="operator", credential_hash="hash"
        )
        authority.add_membership(subject, tenant, actor="operator")
    for subject in (AUDITOR, AUDITOR_2):
        authority.grant_permission(
            subject, TENANT_A, AUDIT_OPERATION, DEF.identity, "read", SCOPE, actor="operator"
        )
    authority.grant_permission(
        WRONG_SCOPE, TENANT_A, AUDIT_OPERATION, DEF.identity, "read", OTHER_SCOPE, actor="operator"
    )
    authority.grant_permission(
        TENANT_B_AUDITOR, TENANT_B, AUDIT_OPERATION, DEF.identity, "read", SCOPE, actor="operator"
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
        occurred_at=OCCURRED,
    )
    recorder.record_attempt(fact)
    return fact


@dataclass(slots=True)
class Bound:
    registry: SessionRegistry
    ticket: HostSession
    policy: HostPolicyAuthority
    toolset: HostAuditReadToolset
    business: Path

    def grants(self) -> SessionGrantSet:
        return self.registry.authorize(self.ticket, child=CHILD, channel=CHANNEL)

    def read(
        self,
        *,
        correlation: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        grants: SessionGrantSet | None = None,
        **extra: object,
    ) -> ToolReply:
        arguments: dict[str, object] = dict(extra)
        if correlation is not None:
            arguments["correlation_id"] = correlation
        if cursor is not None:
            arguments["cursor"] = cursor
        if limit is not None:
            arguments["limit"] = limit
        return self.toolset.dispatch(
            HostToolCall("call-audit", "toolu-audit", AUDIT_READ_TOOL_NAME, arguments),
            grants if grants is not None else self.grants(),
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
    reader: SqliteAuditRecorder | None = None,
    audit_recorder: SqliteAuditRecorder | None = None,
) -> Bound:
    registry = (
        SessionRegistry(authority, clock=clock) if clock is not None else SessionRegistry(authority)
    )
    ticket = registry.open(LoginIdentity(subject, 1), tenant=tenant, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(registry)
    contract = AuditReadContract(
        definition=definition,
        scopes=scopes,
        reader=reader if reader is not None else recorder,
        audit_recorder=audit_recorder if audit_recorder is not None else recorder,
    )
    toolset = HostAuditReadToolset(contract)
    toolset.bind(ticket, child=CHILD, channel=CHANNEL, policy=policy)
    return Bound(registry, ticket, policy, toolset, business)


def body(reply: ToolReply) -> dict[str, object]:
    assert reply.is_error is False
    parsed = json.loads(reply.texts[0])
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def refused(reply: ToolReply) -> None:
    assert reply.is_error is True
    assert reply.texts == ("audit read refused",)


def facts_of(reply: ToolReply) -> list[dict[str, object]]:
    payload = body(reply)
    assert payload["status"] == "OK"
    facts = cast(list[dict[str, object]], payload["facts"])
    for fact in facts:
        assert set(fact) == _FACT_KEYS
    return facts


def audit_rows(business: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(business) as connection:
        return connection.execute(
            "SELECT actor_ref, tenant_id, operation_kind, definition_identity,"
            " decision_class, outcome_class, correlation_id FROM business_audit ORDER BY rowid"
        ).fetchall()


def denied_reads(business: Path, actor: str) -> list[tuple[object, ...]]:
    return [
        row
        for row in audit_rows(business)
        if row[0] == actor and row[2] == "audit_read" and row[4] == "DENIED"
    ]


def canary_rows(business: Path) -> list[tuple[object, ...]]:
    with sqlite3.connect(business) as connection:
        return connection.execute("SELECT note FROM canary_notes").fetchall()


def test_authorized_auditor_reads_only_visible_allowlisted_facts(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    committed = seed(
        recorder,
        correlation="exec-visible-1",
        changes=(AuditChange("library.loan", "LOAN-1", 2),),
    )
    denied = seed(recorder, correlation="exec-visible-2", decision="DENIED", outcome="DENIED")
    seed(
        recorder,
        tenant=TENANT_B,
        correlation="exec-visible-1",
        changes=(AuditChange("library.loan", CANARY, 9),),
    )
    seed(recorder, definition=OTHER_DEF, correlation="exec-visible-3")
    seed(recorder, scopes=(OTHER_SCOPE,), correlation="exec-visible-4")
    seed(recorder, scopes=(SCOPE, OTHER_SCOPE), correlation="exec-visible-5")
    auditor = bind(authority, business, recorder, AUDITOR, TENANT_A)

    listed = facts_of(auditor.read(limit=50))
    assert [fact["event_id"] for fact in listed] == [committed.event_id, denied.event_id]
    assert listed[0]["changes"] == [{"resource": "library.loan", "key": "LOAN-1", "version": 2}]
    assert listed[1]["decision_class"] == "DENIED"
    assert CANARY not in auditor.read(limit=50).texts[0]

    single = facts_of(auditor.read(correlation="exec-visible-1"))
    assert [fact["event_id"] for fact in single] == [committed.event_id]
    assert canary_rows(business) == [(CANARY,)]
    assert denied_reads(business, AUDITOR) == []


def test_business_only_reader_is_refused_and_denial_is_recorded(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-business-1")
    business_reader = bind(authority, business, recorder, BUSINESS, TENANT_A)
    before = audit_rows(business)

    refused(business_reader.read(limit=50))

    after = audit_rows(business)
    assert len(after) == len(before) + 1
    recorded = denied_reads(business, BUSINESS)
    assert len(recorded) == 1
    assert recorded[0][1:] == (
        TENANT_A,
        "audit_read",
        DEF.identity,
        "DENIED",
        "DENIED",
        recorded[0][6],
    )
    assert str(recorded[0][6]) != "exec-business-1"
    assert canary_rows(business) == [(CANARY,)]


def test_wrong_scope_and_wrong_definition_auditors_are_refused(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-scope-1")

    wrong_scope = bind(authority, business, recorder, WRONG_SCOPE, TENANT_A)
    refused(wrong_scope.read(correlation="exec-scope-1"))

    other_definition = bind(authority, business, recorder, AUDITOR, TENANT_A, definition=OTHER_DEF)
    refused(other_definition.read(correlation="exec-scope-1"))
    assert len(denied_reads(business, AUDITOR)) == 1


def test_hidden_correlations_match_nonexistent_evidence_missing(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    hidden_tenant = seed(recorder, tenant=TENANT_B, correlation="exec-hidden-b")
    seed(recorder, definition=OTHER_DEF, correlation="exec-hidden-def")
    seed(recorder, scopes=(OTHER_SCOPE,), correlation="exec-hidden-scope")
    auditor = bind(authority, business, recorder, AUDITOR, TENANT_A)
    before = audit_rows(business)

    def missing(correlation: str) -> dict[str, object]:
        payload = body(auditor.read(correlation=correlation))
        assert payload["status"] == "EVIDENCE_MISSING"
        assert payload["correlation_id"] == correlation
        assert set(payload) == {"status", "correlation_id"}
        return payload

    absent = missing("exec-absent-000")
    for hidden in ("exec-hidden-b", "exec-hidden-def", "exec-hidden-scope"):
        payload = missing(hidden)
        assert {k: v for k, v in payload.items() if k != "correlation_id"} == {
            k: v for k, v in absent.items() if k != "correlation_id"
        }
    assert audit_rows(business) == before

    tenant_b = bind(authority, business, recorder, TENANT_B_AUDITOR, TENANT_B)
    visible_b = facts_of(tenant_b.read(correlation="exec-hidden-b"))
    assert [fact["event_id"] for fact in visible_b] == [hidden_tenant.event_id]
    assert body(tenant_b.read(correlation="exec-visible-absent"))["status"] == "EVIDENCE_MISSING"


def test_corrupt_candidate_row_yields_evidence_missing_without_partial_facts(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    fact = seed(recorder, correlation="exec-corrupt-1")
    with sqlite3.connect(business) as connection:
        connection.execute(
            "UPDATE business_audit SET changes_json = 'not-json' WHERE event_id = ?",
            (fact.event_id,),
        )
    auditor = bind(authority, business, recorder, AUDITOR, TENANT_A)

    by_correlation = body(auditor.read(correlation="exec-corrupt-1"))
    assert by_correlation == {"status": "EVIDENCE_MISSING", "correlation_id": "exec-corrupt-1"}
    listed = body(auditor.read(limit=50))
    assert listed == {"status": "EVIDENCE_MISSING"}
    assert denied_reads(business, AUDITOR) == []


def test_pagination_continuation_revoke_and_subject_binding(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seeded = [seed(recorder, correlation=f"exec-page-{index}") for index in range(5)]
    auditor = bind(authority, business, recorder, AUDITOR, TENANT_A)

    page1 = body(auditor.read(limit=2))
    assert [fact["event_id"] for fact in cast(list[dict[str, object]], page1["facts"])] == [
        seeded[0].event_id,
        seeded[1].event_id,
    ]
    cursor1 = cast(str, page1["next_cursor"])
    page2 = body(auditor.read(cursor=cursor1, limit=2))
    assert [fact["event_id"] for fact in cast(list[dict[str, object]], page2["facts"])] == [
        seeded[2].event_id,
        seeded[3].event_id,
    ]
    cursor2 = cast(str, page2["next_cursor"])
    page3 = body(auditor.read(cursor=cursor2, limit=2))
    assert [fact["event_id"] for fact in cast(list[dict[str, object]], page3["facts"])] == [
        seeded[4].event_id
    ]
    assert page3["next_cursor"] is None
    assert "count" not in page1

    tampered = cursor1[:-2] + ("aa" if not cursor1.endswith("aa") else "bb")
    refused(auditor.read(cursor=tampered, limit=2))

    second = bind(authority, business, recorder, AUDITOR_2, TENANT_A)
    refused(second.read(cursor=cursor1, limit=2, grants=second.grants()))

    authority.revoke_permission(
        AUDITOR, TENANT_A, AUDIT_OPERATION, DEF.identity, "read", SCOPE, actor="operator"
    )
    refused(auditor.read(cursor=cursor1, limit=2))
    assert len(denied_reads(business, AUDITOR)) >= 1


def test_expired_session_is_refused_without_disclosure(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-expired-1")
    now = [1000.0]
    auditor = bind(authority, business, recorder, AUDITOR, TENANT_A, clock=lambda: now[0])
    grants = auditor.grants()
    now[0] += 901.0

    refused(auditor.read(correlation="exec-expired-1", grants=grants))


def test_unavailable_authority_is_refused_without_disclosure(root: Path) -> None:
    authority, authority_path, business, recorder = provision(root)
    seed(recorder, correlation="exec-unavailable-1")
    auditor = bind(authority, business, recorder, AUDITOR, TENANT_A)
    grants = auditor.grants()
    authority_path.unlink()

    refused(auditor.read(correlation="exec-unavailable-1", grants=grants))


def test_unavailable_audit_store_is_refused(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-store-1")
    broken_path = root / "broken.sqlite3"
    broken_recorder = SqliteAuditRecorder(broken_path)
    broken_path.unlink()
    broken_path.mkdir()
    auditor = bind(
        authority,
        business,
        recorder,
        AUDITOR,
        TENANT_A,
        reader=broken_recorder,
        audit_recorder=broken_recorder,
    )

    refused(auditor.read(correlation="exec-store-1"))


def test_self_declared_and_malformed_arguments_are_refused(root: Path) -> None:
    authority, _, business, recorder = provision(root)
    seed(recorder, correlation="exec-args-1")
    auditor = bind(authority, business, recorder, AUDITOR, TENANT_A)

    refused(auditor.read(tenant_id=TENANT_A))
    refused(auditor.read(limit=0))
    refused(auditor.read(limit=101))
    refused(auditor.read(limit=cast(int, cast(object, True))))
    refused(auditor.read(correlation=cast(str, cast(object, 123))))
    refused(
        auditor.toolset.dispatch(
            HostToolCall("call-x", "toolu-x", "not_the_audit_tool", {}),
            auditor.grants(),
        )
    )


def test_audit_operation_target_is_in_the_supported_allowlist() -> None:
    target = OperationTarget(
        operation=AUDIT_OPERATION,
        definition=DEF,
        claims=(PermissionClaim(DEF.identity, "read", "audit.read"),),
        scopes=(SCOPE,),
    )
    assert target.operation == "audit"


def test_gate_reads_fact_recorded_by_real_invoke(root: Path) -> None:
    fixture = conditional_fixture(root, "real-invoke", amount=99_999, layout="standard")
    host = conditional_requester(fixture)
    try:
        order_handle, budget_handle = conditional_handles(host)
        invoked = conditional_invoke(host, order_handle, budget_handle, "req-audit-read-real")
        execution_id = cast(str, invoked["execution_id"])

        authority = AuthorityStore(fixture.authority_path)
        authority.create_account(
            "real-auditor",
            "real-auditor@example.test",
            actor="acceptance-operator",
            credential_hash="hash",
        )
        authority.add_membership("real-auditor", CONDITIONAL_TENANT, actor="acceptance-operator")
        authority.grant_permission(
            "real-auditor",
            CONDITIONAL_TENANT,
            AUDIT_OPERATION,
            conditional_wiring.ROOT_KEY.identity,
            "read",
            CONDITIONAL_SCOPE,
            actor="acceptance-operator",
        )
        recorder = SqliteAuditRecorder(fixture.business)
        auditor = bind(
            authority,
            fixture.business,
            recorder,
            "real-auditor",
            CONDITIONAL_TENANT,
            definition=conditional_wiring.ROOT_KEY,
            scopes=(CONDITIONAL_SCOPE,),
        )

        facts = facts_of(auditor.read(correlation=execution_id))
        assert len(facts) == 1
        fact = facts[0]
        assert fact["actor_ref"] == CONDITIONAL_REQUESTER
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
    finally:
        host.close()
