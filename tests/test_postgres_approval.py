"""PostgreSQL approval persistence evidence on an isolated server.

The host supplies role-separated endpoints through environment variables. Each
case uses a fresh private schema, the independent observer role and the shipped
conditional-approval declarations and handlers; no mock, SQLite substitute or
skipped case stands in for the server. A small host-authority double supplies
the live role/permission/revocation answers the shipped example expects; this
evidence does not claim a real host authentication or policy source.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from codology.actions.binding import BoundAction
from codology.actions.decision import DecisionResult, approve, reject
from codology.actions.engine import ActionResult, invoke
from codology.actions.resume import resume
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, ReadGrant
from conformance.postgres import PostgresConfig, PostgresReadProvider, load_config
from conformance.postgres_approval import (
    MAPS,
    PostgresApprovalObserver,
    bound_next,
    bound_root,
    build_fixture,
    environment,
    host_update_order,
    read_grants,
    request_parameters,
    request_requester,
)
from conformance.postgres_approval_ports import (
    PostgresApprovalProvider,
    approval_provider,
)
from examples.conditional_approval import declarations as d
from examples.conditional_approval.database import FOREIGN_TENANT, TENANT
from examples.conditional_approval.wiring import (
    ROOT_KEY,
    ROOT_NEXT_KEY,
    HostAuthority,
    approver,
    current_graph,
    newer_default_graph,
    outsider,
)

REQUEST = "req-pg-approval-001"
AWAITING = "AWAITING_APPROVAL"
COMMITTED = "COMMITTED"


@pytest.fixture(scope="module")
def config() -> PostgresConfig:
    return load_config()


@dataclass(frozen=True, slots=True)
class Rig:
    case: Path
    reader: PostgresReadProvider
    writer: PostgresApprovalProvider
    observer: PostgresApprovalObserver


def _rig(config: PostgresConfig, tmp_path: Path) -> Rig:
    case = Path(tmp_path.name)
    build_fixture(config, case)
    return Rig(
        case=case,
        reader=PostgresReadProvider(config=config, case=case, maps=MAPS),
        writer=approval_provider(config, case),
        observer=PostgresApprovalObserver(config, case),
    )


def _invoke(
    rig: Rig,
    *,
    request_key: str = REQUEST,
    linked: LinkedDeclarations | None = None,
    action: DefinitionKey | None = None,
    bound: BoundAction | None = None,
) -> ActionResult:
    return invoke(
        linked=current_graph() if linked is None else linked,
        action=ROOT_KEY if action is None else action,
        bound=bound_root() if bound is None else bound,
        provider=rig.writer,
        principal=request_requester(),
        grants=read_grants(),
        parameters=request_parameters(rig.reader),
        request_key=request_key,
    )


def _decide(
    rig: Rig,
    result: ActionResult,
    *,
    decision: str = "APPROVE",
    principal: Principal | None = None,
    authority: HostAuthority | None = None,
    reason: str = "budget confirmed",
    fingerprint: str | None = None,
) -> DecisionResult:
    assert result.execution is not None and result.execution.required_approval is not None
    approval = result.execution.required_approval
    port = approve if decision == "APPROVE" else reject
    return port(
        provider=rig.writer,
        authority_provider=authority or HostAuthority(),
        principal=principal or approver(),
        execution_id=result.execution.execution_id,
        callback_key=approval.callback_key,
        expected_intent_fingerprint=fingerprint or approval.intent_fingerprint,
        reason=reason,
    )


def _resume(
    rig: Rig,
    result: ActionResult,
    *,
    principal: Principal | None = None,
    grants_map: Mapping[DefinitionKey, ReadGrant] | None = None,
    authority: HostAuthority | None = None,
) -> ActionResult:
    assert result.execution is not None and result.execution.required_approval is not None
    return resume(
        provider=rig.writer,
        revisions=(current_graph(), newer_default_graph()),
        bound=bound_root(),
        principal=principal or request_requester(),
        grants=read_grants() if grants_map is None else grants_map,
        execution_id=result.execution.execution_id,
        callback_key=result.execution.required_approval.callback_key,
        authority_provider=authority or HostAuthority(),
    )


def _order(observer: PostgresApprovalObserver, key: str = "PO-1") -> tuple[object, object, object]:
    row = observer.row("orders", key)
    assert row is not None
    return row["status"], row["amount"], row["version"]


def _budget(observer: PostgresApprovalObserver, key: str = "B-1") -> tuple[object, object, object]:
    row = observer.row("budgets", key)
    assert row is not None
    return row["reserved"], row["ceiling"], row["version"]


def _ledger(observer: PostgresApprovalObserver, request_key: str = REQUEST) -> Mapping[str, object]:
    row = observer.row("request_ledger", request_key)
    assert row is not None
    return row


def _outbox_payload(observer: PostgresApprovalObserver) -> tuple[str, dict[str, object]]:
    rows = observer.rows("outbox")
    assert len(rows) == 1
    document = cast(dict[str, object], json.loads(str(rows[0]["payload"])))
    return str(rows[0]["status"]), document


def test_waiting_execution_is_durable_without_business_writes_or_held_transaction(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    result = _invoke(rig, request_key="req-pg-approval-waiting")

    assert result.attempt.code == AWAITING
    assert result.execution is not None
    assert result.execution.deduplicated is False
    assert result.execution.required_approval is not None
    assert result.execution.pinned_manifest

    assert _order(rig.observer) == ("PENDING", 120_000, 1)
    assert _budget(rig.observer) == (0, 1_000_000, 1)
    assert _order(rig.observer, "PO-9") == ("PENDING", 150_000, 1)
    assert _budget(rig.observer, "B-9") == (0, 1_000_000, 1)
    assert rig.observer.count("outbox") == 0
    assert rig.observer.count("approval_decisions") == 0
    assert rig.observer.count("approval_audit") == 0
    assert rig.observer.count("approval_resume_outcomes") == 0

    ledger = _ledger(rig.observer, "req-pg-approval-waiting")
    assert ledger["status"] == AWAITING
    assert ledger["execution_id"] == result.execution.execution_id
    assert ledger["action_version"] == ROOT_KEY.version
    assert ledger["intent_fingerprint"] == result.attempt.intent_fingerprint

    # A separate host connection may write the row while the execution waits.
    host_update_order(config, rig.case, status="PENDING", amount=121_000)
    assert _order(rig.observer) == ("PENDING", 121_000, 1)
    host_update_order(config, rig.case, amount=120_000)
    assert _order(rig.observer) == ("PENDING", 120_000, 1)

    assert rig.writer.decision_transactions == []
    assert rig.writer.resume_transactions == []
    assert rig.writer.outbox_claims == []


def test_authorized_callback_and_resume_use_separate_units_and_one_commit(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    pending = _invoke(rig, request_key="req-pg-approval-commit")
    assert pending.execution is not None and pending.execution.required_approval is not None
    waiting_transaction = rig.writer.ledger_claims[0][4]

    decided = _decide(rig, pending)
    assert decided.attempt.code == AWAITING
    assert decided.decision is not None
    assert decided.execution is not None and decided.execution.deduplicated is False
    decision_transaction = rig.writer.decision_transactions[-1]
    assert decision_transaction != waiting_transaction

    assert rig.observer.count("approval_decisions") == 1
    assert rig.observer.count("approval_audit") == 1
    assert _order(rig.observer) == ("PENDING", 120_000, 1)
    assert _budget(rig.observer) == (0, 1_000_000, 1)
    assert rig.observer.count("outbox") == 0
    assert _ledger(rig.observer, "req-pg-approval-commit")["status"] == AWAITING
    assert rig.writer.outbox_claims == []

    finished = _resume(rig, pending)
    assert finished.attempt.code == COMMITTED, finished.attempt
    assert finished.execution is not None and finished.execution.deduplicated is False
    assert finished.execution.action == ROOT_KEY
    resume_transaction = rig.writer.resume_transactions[-1]
    assert resume_transaction not in {waiting_transaction, decision_transaction}
    assert len(finished.writes) == 2
    assert {item.transaction for item in finished.writes} == {resume_transaction}
    assert rig.writer.outbox_claims[-1][2] == resume_transaction

    assert _order(rig.observer) == ("APPROVED", 120_000, 2)
    assert _budget(rig.observer) == (120_000, 1_000_000, 2)
    assert _order(rig.observer, "PO-9") == ("PENDING", 150_000, 1)
    assert _budget(rig.observer, "B-9") == (0, 1_000_000, 1)

    ledger = _ledger(rig.observer, "req-pg-approval-commit")
    assert ledger["status"] == COMMITTED
    assert ledger["action_version"] == ROOT_KEY.version
    assert ledger["execution_id"] == finished.execution.execution_id
    assert ledger["intent_fingerprint"] == finished.attempt.intent_fingerprint

    assert rig.observer.count("approval_decisions") == 1
    assert rig.observer.count("approval_audit") == 1
    outcomes = rig.observer.rows("approval_resume_outcomes")
    assert [row["outcome"] for row in outcomes] == [COMMITTED]

    status, document = _outbox_payload(rig.observer)
    assert status == "PENDING"
    assert document["execution_id"] == finished.execution.execution_id
    assert document["action"] == {"identity": ROOT_KEY.identity, "version": ROOT_KEY.version}
    assert document["effect"] == {
        "identity": d.NotifyWarehouse.identity,
        "version": d.NotifyWarehouse.version,
    }
    assert document["approver"] == "carol"
    payload = cast(Mapping[str, object], document["payload"])
    assert payload["approved_amount"] == 120_000


def test_pinned_manifest_survives_a_new_default_and_commits_the_pinned_revision(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    first = _invoke(rig, request_key="req-pg-approval-pinned")
    assert first.execution is not None and first.execution.required_approval is not None

    replayed = _invoke(
        rig,
        request_key="req-pg-approval-pinned",
        linked=newer_default_graph(),
        action=ROOT_NEXT_KEY,
        bound=bound_next(),
    )
    assert replayed.attempt.code == AWAITING
    assert replayed.execution is not None and replayed.execution.deduplicated is True
    assert replayed.execution.execution_id == first.execution.execution_id
    assert replayed.execution.pinned_manifest == first.execution.pinned_manifest
    assert replayed.execution.action == ROOT_KEY
    assert rig.observer.count("request_ledger") == 1

    _decide(rig, first)
    finished = _resume(rig, first)
    assert finished.attempt.code == COMMITTED
    assert finished.execution is not None and finished.execution.action == ROOT_KEY
    assert _ledger(rig.observer, "req-pg-approval-pinned")["action_version"] == ROOT_KEY.version
    assert _order(rig.observer) == ("APPROVED", 120_000, 2)
    assert _budget(rig.observer) == (120_000, 1_000_000, 2)
    assert _outbox_payload(rig.observer)[0] == "PENDING"


def test_wrong_actor_tenant_and_fingerprint_deny_without_business_writes(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    pending = _invoke(rig, request_key="req-pg-approval-denied")

    unauthorized = _decide(
        rig,
        pending,
        principal=outsider(),
        authority=HostAuthority(roles=(), permissions=()),
    )
    foreign = _decide(
        rig,
        pending,
        principal=Principal("carol", FOREIGN_TENANT, frozenset({d.APPROVE_PERMISSION})),
    )
    misuse = _decide(rig, pending, fingerprint="0" * 64)

    assert unauthorized.attempt.code == "DENIED" and unauthorized.decision is None
    assert foreign.attempt.code == "DENIED" and foreign.decision is None
    assert misuse.attempt.code == "DENIED"
    assert misuse.attempt.reason == "KEY_MISUSE" and misuse.decision is None

    assert rig.observer.count("approval_decisions") == 0
    assert rig.observer.count("approval_audit") == 3
    assert _order(rig.observer) == ("PENDING", 120_000, 1)
    assert _budget(rig.observer) == (0, 1_000_000, 1)
    assert rig.observer.count("outbox") == 0
    assert rig.observer.count("approval_resume_outcomes") == 0
    assert _ledger(rig.observer, "req-pg-approval-denied")["status"] == AWAITING
    assert len(rig.writer.decision_transactions) == 3
    assert rig.writer.resume_transactions == []


def test_material_change_mints_a_new_approval_then_commits_once(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    pending = _invoke(rig, request_key="req-pg-approval-changed")
    assert pending.execution is not None and pending.execution.required_approval is not None
    old = pending.execution.required_approval
    _decide(rig, pending)

    host_update_order(config, rig.case, amount=150_000)
    changed = _resume(rig, pending)
    assert changed.attempt.code == AWAITING
    assert changed.attempt.reason == "REAPPROVAL_REQUIRED"
    assert changed.execution is not None and changed.execution.required_approval is not None
    new = changed.execution.required_approval
    assert new.callback_key != old.callback_key
    assert new.intent_fingerprint != old.intent_fingerprint
    assert _order(rig.observer) == ("PENDING", 150_000, 1)
    assert _budget(rig.observer) == (0, 1_000_000, 1)
    assert rig.observer.count("outbox") == 0
    assert [row["outcome"] for row in rig.observer.rows("approval_resume_outcomes")] == [
        "REAPPROVAL"
    ]

    stale = _resume(rig, pending)
    assert stale.attempt.reason == "KEY_MISUSE"
    assert _order(rig.observer) == ("PENDING", 150_000, 1)
    assert _budget(rig.observer) == (0, 1_000_000, 1)

    _decide(rig, changed)
    finished = _resume(rig, changed)
    assert finished.attempt.code == COMMITTED
    assert _order(rig.observer) == ("APPROVED", 150_000, 2)
    assert _budget(rig.observer) == (150_000, 1_000_000, 2)
    assert _outbox_payload(rig.observer)[0] == "PENDING"
    outcomes = [str(row["outcome"]) for row in rig.observer.rows("approval_resume_outcomes")]
    assert sorted(outcomes) == [COMMITTED, "REAPPROVAL"]


def test_revoked_approval_mints_a_new_one_and_writes_no_business_state(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    pending = _invoke(rig, request_key="req-pg-approval-revoked")
    assert pending.execution is not None and pending.execution.required_approval is not None
    old = pending.execution.required_approval
    _decide(rig, pending)

    revoked = HostAuthority(revoked={old.approval_id})
    changed = _resume(rig, pending, authority=revoked)
    assert changed.attempt.code == AWAITING
    assert changed.attempt.reason == "REAPPROVAL_REQUIRED"
    assert changed.execution is not None and changed.execution.required_approval is not None
    assert changed.execution.required_approval.approval_id != old.approval_id
    assert _order(rig.observer) == ("PENDING", 120_000, 1)
    assert _budget(rig.observer) == (0, 1_000_000, 1)
    assert rig.observer.count("outbox") == 0
    assert [row["outcome"] for row in rig.observer.rows("approval_resume_outcomes")] == [
        "REAPPROVAL"
    ]

    _decide(rig, changed)
    finished = _resume(rig, changed)
    assert finished.attempt.code == COMMITTED
    assert _order(rig.observer) == ("APPROVED", 120_000, 2)
    assert _budget(rig.observer) == (120_000, 1_000_000, 2)
    assert _outbox_payload(rig.observer)[0] == "PENDING"


def test_duplicate_callback_and_replayed_resume_add_no_business_write(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    pending = _invoke(rig, request_key="req-pg-approval-duplicate")

    first = _decide(rig, pending)
    duplicate = _decide(rig, pending)
    assert first.decision is not None
    assert duplicate.decision is not None
    assert duplicate.execution is not None and duplicate.execution.deduplicated is True
    assert rig.observer.count("approval_decisions") == 1
    assert rig.observer.count("approval_audit") == 2
    assert _order(rig.observer) == ("PENDING", 120_000, 1)
    assert _budget(rig.observer) == (0, 1_000_000, 1)
    assert rig.observer.count("outbox") == 0

    finished = _resume(rig, pending)
    assert finished.attempt.code == COMMITTED
    assert len(finished.writes) == 2
    assert len(rig.writer.resume_transactions) == 1
    assert [row["outcome"] for row in rig.observer.rows("approval_resume_outcomes")] == [COMMITTED]

    again = _resume(rig, pending)
    assert again.attempt.code == COMMITTED
    assert again.execution is not None and again.execution.deduplicated is True
    assert again.writes == ()
    assert len(rig.writer.resume_transactions) == 1
    assert rig.observer.count("approval_decisions") == 1
    assert rig.observer.count("approval_audit") == 2
    assert _order(rig.observer) == ("APPROVED", 120_000, 2)
    assert _budget(rig.observer) == (120_000, 1_000_000, 2)
    assert _outbox_payload(rig.observer)[0] == "PENDING"


def test_resume_without_live_rights_cannot_write_business_state(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    pending = _invoke(rig, request_key="req-pg-approval-rights")
    _decide(rig, pending)

    limited = Principal("alice", TENANT, frozenset({"purchase_order.read"}))
    without_permission = _resume(rig, pending, principal=limited)
    without_grant = _resume(rig, pending, grants_map={})
    assert without_permission.attempt.code == "DENIED"
    assert without_grant.attempt.code == "DENIED"
    assert rig.writer.resume_transactions == []
    assert _order(rig.observer) == ("PENDING", 120_000, 1)
    assert _budget(rig.observer) == (0, 1_000_000, 1)
    assert rig.observer.count("outbox") == 0
    assert rig.observer.count("approval_resume_outcomes") == 0
    assert _ledger(rig.observer, "req-pg-approval-rights")["status"] == AWAITING

    finished = _resume(rig, pending)
    assert finished.attempt.code == COMMITTED
    assert len(rig.writer.resume_transactions) == 1
    assert _order(rig.observer) == ("APPROVED", 120_000, 2)
    assert _budget(rig.observer) == (120_000, 1_000_000, 2)
    assert _outbox_payload(rig.observer)[0] == "PENDING"


def test_rejected_decision_ends_without_business_or_outbox_state(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    pending = _invoke(rig, request_key="req-pg-approval-reject")

    rejected = _decide(rig, pending, decision="REJECT", reason="budget withdrawn")
    assert rejected.attempt.code == "REJECTED"
    assert rejected.decision is not None
    assert _ledger(rig.observer, "req-pg-approval-reject")["status"] == "REJECTED"
    assert _order(rig.observer) == ("PENDING", 120_000, 1)
    assert _budget(rig.observer) == (0, 1_000_000, 1)
    assert rig.observer.count("outbox") == 0
    assert rig.observer.count("approval_resume_outcomes") == 0
    assert rig.writer.resume_transactions == []


def test_environment_record_contains_only_non_secret_facts(config: PostgresConfig) -> None:
    facts = environment(config)

    assert facts.ddl_sha256 and facts.seed_sha256
    assert facts.isolation == "read committed"
    assert facts.writer_read_only == "off"
    assert facts.reader_read_only == "on"
    assert facts.observer_read_only == "on"
    assert facts.autocommit == "off"
