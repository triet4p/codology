"""PostgreSQL transactional-outbox evidence on an isolated server.

The host supplies role-separated endpoints through environment variables. Each
case uses a fresh private schema, the independent observer role and the shipped
break-glass declarations and handlers; no mock, SQLite substitute or skipped
case stands in for the server. No effect is delivered and no relay runs: the
evidence covers enqueue, dedup and rollback only.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from codology.actions.binding import (
    BoundAction,
    Capability,
    EffectSessionMismatch,
    MissingCapability,
    SessionPlan,
    bind_action,
)
from codology.actions.engine import ActionResult, invoke
from codology.actions.ledger import LedgerEntry, RequestScope, serialize
from codology.actions.outbox import (
    EffectConflict,
    EffectEnvelope,
    declared_effects,
    enqueue,
    envelope,
    payload_of,
)
from codology.actions.ports import Assignment, Condition, GuardedWrite
from codology.model.snapshot import snapshot
from conformance.postgres import PostgresConfig, PostgresReadProvider, load_config
from conformance.postgres_outbox import (
    FAULT_OUTBOX_DDL,
    MAPS,
    OUTBOX_DDL,
    OutboxObserver,
    bound_root,
    build_fixture,
    deployment,
    environment,
    outbox_provider,
    read_grants,
    request_parameters,
)
from conformance.postgres_unit import PostgresWriteProvider
from examples.break_glass_access import model
from examples.break_glass_access.access_control import (
    GrantAccess,
    NotificationPayload,
    NotifyLocalSink,
)
from examples.break_glass_access.database import SCOPE, TENANT
from examples.break_glass_access.wiring import AUDIT_KEY, GRANT_KEY, ROOT_KEY, requester


@pytest.fixture(scope="module")
def config() -> PostgresConfig:
    return load_config()


@dataclass(frozen=True, slots=True)
class Rig:
    case: Path
    reader: PostgresReadProvider
    writer: PostgresWriteProvider
    observer: OutboxObserver


def _rig(config: PostgresConfig, tmp_path: Path, *, outbox_ddl: str | None = OUTBOX_DDL) -> Rig:
    case = Path(tmp_path.name)
    build_fixture(config, case, outbox_ddl=outbox_ddl)
    return Rig(
        case=case,
        reader=PostgresReadProvider(config=config, case=case, maps=MAPS),
        writer=outbox_provider(config, case),
        observer=OutboxObserver(config, case),
    )


def _parameters(rig: Rig) -> dict[str, object]:
    return request_parameters(rig.reader)


def _invoke(
    rig: Rig,
    *,
    parameters: Mapping[str, object] | None = None,
    request_key: str,
    bound: BoundAction | None = None,
) -> ActionResult:
    return invoke(
        linked=model.link_model(),
        action=ROOT_KEY,
        bound=bound_root() if bound is None else bound,
        provider=rig.writer,
        principal=requester(),
        grants=read_grants(),
        parameters=_parameters(rig) if parameters is None else parameters,
        request_key=request_key,
    )


def _grant_write(*, version: int = 1) -> GuardedWrite:
    return GuardedWrite(
        GRANT_KEY.identity,
        "AGR-1",
        version,
        (Assignment("status", "set", "GRANTED"),),
        (Condition("status", "==", "PENDING"),),
        tenant=TENANT,
        scopes=(SCOPE,),
    )


def _session_write(*, version: int = 1) -> GuardedWrite:
    return GuardedWrite(
        AUDIT_KEY.identity,
        "AS-1",
        version,
        (Assignment("status", "set", "OPEN"),),
        (Condition("status", "==", "NEW"),),
        tenant=TENANT,
        scopes=(SCOPE,),
    )


def _entry(request_key: str) -> LedgerEntry:
    return LedgerEntry(
        RequestScope(TENANT, "alice", ROOT_KEY.identity),
        request_key,
        "canonical-intent",
        "execution-outbox",
        ROOT_KEY.version,
        "COMMITTED",
        "stored-result",
    )


def _envelope(
    parameters: Mapping[str, object], *, execution_id: str, duration: int = 30
) -> EffectEnvelope:
    specs = declared_effects(GrantAccess, model.link_model())
    intent = enqueue(
        specs,
        NotifyLocalSink,
        payload_of(
            NotificationPayload,
            request=parameters["request"],
            session=parameters["session"],
            duration_minutes=duration,
        ),
        execution_id,
    )
    return envelope(intent, execution_id=execution_id, action=ROOT_KEY, approver=None)


def _grant_state(observer: OutboxObserver) -> tuple[object, object]:
    row = observer.row("grant_requests", "AGR-1")
    assert row is not None
    return row["status"], row["version"]


def _session_state(observer: OutboxObserver) -> tuple[object, object]:
    row = observer.row("audit_sessions", "AS-1")
    assert row is not None
    return row["status"], row["version"]


def _plan() -> SessionPlan:
    plan = bound_root().session
    assert plan is not None
    return plan


def test_outbox_intent_ledger_and_business_rows_share_one_transaction(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)

    result = _invoke(rig, request_key="req-pg-outbox-commit")

    assert result.attempt.code == "COMMITTED"
    assert result.execution is not None and result.execution.deduplicated is False
    assert len(result.writes) == 2
    transaction = result.writes[0].transaction
    assert transaction.isdecimal()
    assert {item.transaction for item in result.writes} == {transaction}
    assert rig.writer.ledger_claims[0][4] == transaction
    assert len(rig.writer.outbox_claims) == 1
    assert rig.writer.outbox_claims[0][2] == transaction

    assert _grant_state(rig.observer) == ("GRANTED", 2)
    assert _session_state(rig.observer) == ("OPEN", 2)
    assert rig.observer.count("request_ledger") == 1
    ledger = rig.observer.row("request_ledger", "req-pg-outbox-commit")
    assert ledger is not None
    assert (ledger["tenant"], ledger["principal"], ledger["action"]) == (
        TENANT,
        "alice",
        ROOT_KEY.identity,
    )
    assert ledger["execution_id"] == result.execution.execution_id

    rows = rig.observer.rows("outbox")
    assert len(rows) == 1
    outbox = rows[0]
    assert outbox["status"] == "PENDING"
    assert outbox["id"] == f"{result.execution.execution_id}:{NotifyLocalSink.identity}"
    assert outbox["dedup_id"] == rig.writer.outbox_claims[0][1]
    document = cast(dict[str, object], json.loads(str(outbox["payload"])))
    assert document["execution_id"] == result.execution.execution_id
    assert document["effect"] == {
        "identity": NotifyLocalSink.identity,
        "version": NotifyLocalSink.version,
    }
    assert document["action"] == {"identity": ROOT_KEY.identity, "version": ROOT_KEY.version}
    assert document["approver"] is None
    assert document["dedup_id"] == outbox["dedup_id"]
    payload = cast(dict[str, object], document["payload"])
    assert payload["duration_minutes"] == 30


def test_uncommitted_intent_is_invisible_until_the_single_commit(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    parameters = _parameters(rig)
    effect = _envelope(parameters, execution_id="execution-outbox-visibility")
    before = (_grant_state(rig.observer), _session_state(rig.observer))

    unit = rig.writer.begin(_plan())
    try:
        unit.apply(_grant_write())
        unit.apply(_session_write())
        unit.record(_entry("req-pg-outbox-visibility"))
        assert unit.record_effect(effect) is True

        assert (_grant_state(rig.observer), _session_state(rig.observer)) == before
        assert rig.observer.count("request_ledger") == 0
        assert rig.observer.count("outbox") == 0

        unit.commit()
        transaction = unit.transaction
    finally:
        unit.close()

    assert _grant_state(rig.observer) == ("GRANTED", 2)
    assert _session_state(rig.observer) == ("OPEN", 2)
    assert rig.observer.count("request_ledger") == 1
    assert rig.observer.count("outbox") == 1
    stored = rig.observer.row("outbox", effect.id)
    assert stored is not None
    assert stored["payload"] == serialize(effect.document())
    assert rig.writer.outbox_claims == [(effect.id, effect.intent.dedup_id, transaction)]
    assert rig.writer.ledger_claims[-1][4] == transaction


def test_replay_does_not_enqueue_again(config: PostgresConfig, tmp_path: Path) -> None:
    rig = _rig(config, tmp_path)
    parameters = _parameters(rig)

    first = _invoke(rig, parameters=parameters, request_key="req-pg-outbox-replay")
    assert first.attempt.code == "COMMITTED" and first.execution is not None
    committed = rig.observer.rows("outbox")
    assert len(committed) == 1

    replayed = _invoke(rig, parameters=parameters, request_key="req-pg-outbox-replay")

    assert replayed.attempt.code == "COMMITTED"
    assert replayed.execution is not None and replayed.execution.deduplicated is True
    assert replayed.execution.execution_id == first.execution.execution_id
    assert replayed.writes == ()
    assert len(rig.writer.outbox_claims) == 1
    assert rig.observer.rows("outbox") == committed
    assert _grant_state(rig.observer) == ("GRANTED", 2)
    assert _session_state(rig.observer) == ("OPEN", 2)
    assert rig.observer.count("request_ledger") == 1


def test_dedup_conflict_rolls_back_every_partial_write(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    parameters = _parameters(rig)
    first = _envelope(parameters, execution_id="execution-conflict-a", duration=30)
    second = _envelope(parameters, execution_id="execution-conflict-b", duration=45)
    assert first.intent.dedup_id == second.intent.dedup_id
    before = (_grant_state(rig.observer), _session_state(rig.observer))

    unit = rig.writer.begin(_plan())
    try:
        unit.apply(_grant_write())
        unit.record(_entry("req-pg-outbox-conflict"))
        assert unit.record_effect(first) is True
        with pytest.raises(EffectConflict):
            unit.record_effect(second)
        unit.rollback()
    finally:
        unit.close()

    assert (_grant_state(rig.observer), _session_state(rig.observer)) == before
    assert rig.observer.count("request_ledger") == 0
    assert rig.observer.count("outbox") == 0


def test_missing_outbox_capability_and_wrong_enlistment_refuse_before_state(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path)
    published = snapshot(model.link_model())
    before = (_grant_state(rig.observer), _session_state(rig.observer))

    with pytest.raises(MissingCapability):
        bind_action(
            published,
            deployment(capabilities=frozenset({Capability.ATOMIC_TRANSACTION})),
            ROOT_KEY,
        )
    with pytest.raises(MissingCapability):
        bind_action(published, deployment(effect_dedup=None), ROOT_KEY)
    with pytest.raises(EffectSessionMismatch):
        bind_action(published, deployment(outbox_session="postgres:elsewhere"), ROOT_KEY)
    with pytest.raises(EffectSessionMismatch):
        bind_action(published, deployment(enlist_outbox=False), ROOT_KEY)

    assert (_grant_state(rig.observer), _session_state(rig.observer)) == before
    assert rig.observer.count("request_ledger") == 0
    assert rig.observer.count("outbox") == 0


def test_failed_outbox_insert_rolls_back_business_and_ledger(
    config: PostgresConfig, tmp_path: Path
) -> None:
    rig = _rig(config, tmp_path, outbox_ddl=FAULT_OUTBOX_DDL)

    result = _invoke(rig, request_key="req-pg-outbox-failure")

    assert result.attempt.code == "UNKNOWN"
    assert result.execution is None
    assert result.writes == ()
    assert _grant_state(rig.observer) == ("PENDING", 1)
    assert _session_state(rig.observer) == ("NEW", 1)
    assert rig.observer.count("request_ledger") == 0
    assert rig.observer.count("outbox") == 0
    assert rig.writer.outbox_claims == []


def test_environment_record_contains_only_non_secret_facts(config: PostgresConfig) -> None:
    facts = environment(config)

    assert facts.ddl_sha256 and facts.seed_sha256
    assert facts.isolation == "read committed"
    assert facts.writer_read_only == "off"
    assert facts.reader_read_only == "on"
    assert facts.observer_read_only == "on"
    assert facts.autocommit == "off"
