"""Prove the durable Budget path to its Action across a process boundary.

The pytest process only provisions disposable file-backed resources and moves
one opaque locator through child stdin/stdout.  Every host, store, provider,
session and Action invocation lives in a short-lived child process; business
state is judged afterwards by a separate read-only observer, never by the
payload that claims success.
"""

from __future__ import annotations

import gc
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
from run_durable_action_process import (
    HOST_NAMESPACE,
    ISSUER,
    ISSUER_B,
    ISSUER_B_CREDENTIAL,
    ISSUER_CREDENTIAL,
    LINEAGE,
    NAMESPACE,
    NOW,
    PIN_REFERENCE,
    RESOLVER,
    RESOLVER_B,
    RESOLVER_B_CREDENTIAL,
    RESOLVER_CREDENTIAL,
    TRUST_ROOT,
    UNENROLLED_CREDENTIAL,
    Case,
)

from codology.adapters.sqlite.durable_store import SQLiteDurableLocatorStore
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.resolver_trust import ResolverTrustStore
from codology.read.durable_locator import (
    DurableLocatorError,
    LocatorTarget,
    new_locator_record,
)
from codology.read.typed_object import KeyEntry
from examples.conditional_approval import database, wiring
from examples.conditional_approval import declarations as d
from examples.conditional_approval.host_acceptance_observer import (
    observe,  # pyright: ignore[reportPrivateUsage]
)
from examples.conditional_approval.host_acceptance_support import (
    REQUESTER,
    SCOPE,
    TENANT,
    WRONG_SCOPE,
    ObservedState,
    make_fixture,  # pyright: ignore[reportPrivateUsage]
    make_raw_provider,  # pyright: ignore[reportPrivateUsage]
)

_REPO = Path(__file__).resolve().parents[1]
_RUNNER = Path(__file__).with_name("run_durable_action_process.py")
_LANE = _REPO / ".tmp" / "host-durable-action-process"
_TAG = "fixture"

EXPECTED_ORDERS = (
    ("PO-1", TENANT, SCOPE, "APPROVED", 99_999, 2),
    ("PO-9", database.FOREIGN_TENANT, SCOPE, "PENDING", 150_000, 1),
    ("PO-SCOPE-CANARY", TENANT, "scope-canary", "CANARY_SCOPE_SENTINEL", 11, 1),
)
_SAME_KEY_CANARY = ("B-1", TENANT, "scope-canary", "CANARY_SAME_KEY_SENTINEL", 7, 1)
_EXPECTED_BUDGETS = (
    ("B-1", TENANT, SCOPE, 1_000_000, 99_999, 2),
    ("B-9", database.FOREIGN_TENANT, SCOPE, 1_000_000, 0, 1),
)
_EXPECTED_LEDGER = {
    "tenant": TENANT,
    "principal": REQUESTER,
    "action": d.ROOT,
    "request_key": wiring.REQUEST_KEY,
    "action_version": "2.0.0",
    "status": "COMMITTED",
}
_EXPECTED_WRITES = (
    (wiring.ORDER_KEY.identity, "PO-1"),
    (wiring.BUDGET_KEY.identity, "B-1"),
)


class WorkerBlocked(RuntimeError):
    """A child process could not start or finish its setup."""


@dataclass(frozen=True, slots=True)
class _Issued:
    locator: str
    order_handle: str
    budget_handle: str
    pid: int


def prepare_case(
    root: Path,
    *,
    issuer_id: str = ISSUER,
    issuer_credential: str = ISSUER_CREDENTIAL,
    resolver_id: str = RESOLVER,
    resolver_credential: str = RESOLVER_CREDENTIAL,
    resolver_audience: str | None = None,
    enroll_resolver: bool = True,
) -> Case:
    audience = resolver_id if resolver_audience is None else resolver_audience
    fixture = make_fixture(root, _TAG, amount=99_999, layout="standard")
    HostKeyRegistry(make_raw_provider(fixture), (wiring.BUDGET_KEY,)).issue(
        KeyEntry(wiring.BUDGET_KEY, TENANT, "B-1")
    )

    store_path = fixture.root / "durable-locators.sqlite3"
    SQLiteDurableLocatorStore(
        store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    ).initialize()
    trust_path = fixture.root / "resolver-trust.sqlite3"
    trust = ResolverTrustStore(trust_path)
    trust.initialize()
    trust.enroll(
        host_id=issuer_id,
        role="issuer",
        namespace=NAMESPACE,
        audience=audience,
        credential=issuer_credential,
        expires_at=NOW + 100,
    )
    if enroll_resolver:
        trust.enroll(
            host_id=resolver_id,
            role="resolver",
            namespace=NAMESPACE,
            audience=audience,
            credential=resolver_credential,
            expires_at=NOW + 100,
        )
    return Case(
        root=fixture.root,
        fixture=fixture,
        store_path=store_path,
        trust_path=trust_path,
        issuer_id=issuer_id,
        issuer_credential=issuer_credential,
        resolver_id=resolver_id,
        resolver_credential=resolver_credential,
        audience=audience,
    )


def _case_payload(case: Case) -> dict[str, object]:
    return {
        "root": str(case.root),
        "business": str(case.fixture.business),
        "authority": str(case.fixture.authority_path),
        "layout": case.fixture.layout,
        "store_path": str(case.store_path),
        "trust_path": str(case.trust_path),
        "issuer_id": case.issuer_id,
        "issuer_credential": case.issuer_credential,
        "resolver_id": case.resolver_id,
        "resolver_credential": case.resolver_credential,
        "audience": case.audience,
    }


def _child(mode: str, payload: dict[str, object]) -> dict[str, object]:
    environment = {
        name: os.environ[name]
        for name in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
        if name in os.environ
    }
    environment["PYTHONPATH"] = os.pathsep.join(
        str(path) for path in (str(_REPO), *sys.path) if path
    )
    try:
        result = subprocess.run(
            [sys.executable, str(_RUNNER), mode],
            input=json.dumps(payload),
            cwd=_REPO,
            text=True,
            capture_output=True,
            check=False,
            timeout=180,
            env=environment,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorkerBlocked(f"{mode} worker could not run: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout)[-1500:].strip()
        raise WorkerBlocked(f"{mode} worker failed ({result.returncode}): {detail}")
    try:
        decoded = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise WorkerBlocked(f"{mode} worker returned invalid JSON: {exc}") from exc
    if not isinstance(decoded, dict):
        raise WorkerBlocked(f"{mode} worker returned a non-object result")
    result = cast(dict[str, object], decoded)
    if result.get("status") == "worker_error":
        raise WorkerBlocked(f"{mode} worker error: {result.get('error')}")
    return result


def issue_locator(case: Case, operation_ref: str) -> _Issued:
    result = _child(
        "issue",
        {
            **_case_payload(case),
            "subject": REQUESTER,
            "tenant": TENANT,
            "operation_ref": operation_ref,
        },
    )
    locator = result.get("locator")
    order_handle = result.get("order_handle")
    budget_handle = result.get("budget_handle")
    pid = result.get("pid")
    if not isinstance(locator, str) or not isinstance(order_handle, str):
        raise WorkerBlocked("issuer worker returned invalid handles")
    if not isinstance(budget_handle, str) or not isinstance(pid, int):
        raise WorkerBlocked("issuer worker returned invalid handles")
    return _Issued(locator, order_handle, budget_handle, pid)


def _probe(
    case: Case,
    locator: str,
    *,
    subject: str = REQUESTER,
    tenant: str = TENANT,
    expected_definition: str = "budget",
) -> dict[str, object]:
    result = _child(
        "probe",
        {
            **_case_payload(case),
            "subject": subject,
            "tenant": tenant,
            "locator": locator,
            "expected_definition": expected_definition,
        },
    )
    probe = result.get("probe")
    if not isinstance(probe, dict):
        raise WorkerBlocked("probe worker returned no probe result")
    return cast(dict[str, object], probe)


def invoke_worker(
    case: Case,
    *,
    locator: str | None,
    old_locator: str | None,
    old_order_handle: str | None,
    probe: bool,
) -> dict[str, object]:
    result = _child(
        "invoke",
        {
            **_case_payload(case),
            "subject": REQUESTER,
            "tenant": TENANT,
            "locator": locator,
            "old_budget_handle": old_locator,
            "old_order_handle": old_order_handle,
            "order_mode": "old" if old_order_handle is not None else "fresh",
            "locator_mode": "old_budget_handle" if old_locator is not None else "durable",
            "probe": probe,
        },
    )
    probe_result = result.get("probe")
    if probe and not isinstance(probe_result, dict):
        raise WorkerBlocked("invoke worker returned no probe result")
    reply = result.get("reply")
    if not isinstance(reply, dict):
        raise WorkerBlocked("invoke worker returned no reply")
    return {"probe": probe_result, "reply": reply, "pid": result.get("pid")}


def state_rows(state: ObservedState) -> dict[str, list[list[object]]]:
    return {
        "orders": [list(row) for row in state.orders],
        "budgets": [list(row) for row in state.budgets],
        "ledger": [list(row) for row in state.ledger],
        "decisions": [list(row) for row in state.decisions],
        "audit": [list(row) for row in state.audit],
        "resume_outcomes": [list(row) for row in state.resume_outcomes],
        "outbox": [list(row) for row in state.outbox],
    }


def _sqlite_snapshot_digest(path: Path) -> str:
    snapshot: list[tuple[str, list[tuple[object, ...]]]] = []
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA query_only = ON")
        names = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for (raw_name,) in names:
            name = str(raw_name)
            quoted = name.replace('"', '""')
            columns = [
                str(row[1])
                for row in connection.execute(f'PRAGMA table_info("{quoted}")').fetchall()
            ]
            order = ", ".join('"' + column.replace('"', '""') + '"' for column in columns)
            rows = connection.execute(f'SELECT * FROM "{quoted}" ORDER BY {order}').fetchall()
            snapshot.append((name, [tuple(row) for row in rows]))
    content = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def _record_facts(case: Case, locator: str) -> dict[str, object]:
    store = SQLiteDurableLocatorStore(
        case.store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    )
    try:
        record = store.get(locator, namespace_id=NAMESPACE, audience=case.audience)
    except DurableLocatorError:
        return {"error": "record"}
    with closing(sqlite3.connect(case.store_path)) as connection:
        lifecycle = connection.execute(
            "SELECT state FROM durable_locator_lifecycle WHERE record_id = ?", (locator,)
        ).fetchone()
    return {
        "issuer_id": record.issuer_id,
        "lineage": record.lineage,
        "audience": record.audience,
        "pin_reference": record.pin_reference,
        "target": {
            "kind": record.target.kind,
            "definition_identity": record.target.definition_identity,
            "definition_version": record.target.definition_version,
            "host_namespace": record.target.host_namespace,
            "tenant": record.target.tenant,
            "canonical_key": record.target.canonical_key,
            "scope": record.target.scope,
            "observed_revision": record.target.observed_revision,
        },
        "state": None if lifecycle is None else str(lifecycle[0]),
    }


def _snapshot(case: Case, locator: str | None) -> dict[str, object]:
    return {
        "observe": state_rows(observe(case.fixture.business, case.fixture.layout)),
        "business_digest": _sqlite_snapshot_digest(case.fixture.business),
        "locator_digest": _sqlite_snapshot_digest(case.store_path),
        "record": None if locator is None else _record_facts(case, locator),
    }


def manifest_for(
    case: Case, *, orders: tuple[tuple[object, ...], ...] = EXPECTED_ORDERS
) -> dict[str, object]:
    return {
        "namespace_id": NAMESPACE,
        "issuer_id": case.issuer_id,
        "audience": case.audience,
        "lineage": LINEAGE,
        "pin_reference": PIN_REFERENCE,
        "host_namespace": HOST_NAMESPACE,
        "record_state": "active",
        "target": {
            "kind": "object",
            "definition_identity": wiring.BUDGET_KEY.identity,
            "definition_version": wiring.BUDGET_KEY.version,
            "host_namespace": HOST_NAMESPACE,
            "tenant": TENANT,
            "canonical_key": "B-1",
            "scope": SCOPE,
            "observed_revision": 1,
        },
        "resolved": {
            "definition_identity": wiring.BUDGET_KEY.identity,
            "definition_version": wiring.BUDGET_KEY.version,
            "key": "B-1",
            "revision": 1,
            "scope": SCOPE,
            "values": {"ceiling": 1_000_000, "reserved": 0},
        },
        "expected_writes": [list(item) for item in _EXPECTED_WRITES],
        "orders": [list(row) for row in orders],
        "budgets": [list(row) for row in _EXPECTED_BUDGETS],
        "ledger": _EXPECTED_LEDGER,
        "outbox_status": "PENDING",
    }


def _write_manifest(case: Case, manifest: dict[str, object]) -> Path:
    path = case.root / "expected.json"
    path.write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return path


def _read_manifest(path: Path) -> dict[str, object]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise AssertionError("the expected manifest is not an object")
    return cast(dict[str, object], loaded)


def _assert_record_matches(record: object, manifest: dict[str, object]) -> None:
    assert isinstance(record, dict)
    assert record["issuer_id"] == manifest["issuer_id"]
    assert record["lineage"] == manifest["lineage"]
    assert record["audience"] == manifest["audience"]
    assert record["pin_reference"] == manifest["pin_reference"]
    assert record["target"] == manifest["target"]
    assert record["state"] == manifest["record_state"]


def assert_positive_observation(
    observed: dict[str, list[list[object]]], manifest: dict[str, object]
) -> None:
    assert observed["orders"] == manifest["orders"]
    assert observed["budgets"] == manifest["budgets"]
    assert observed["decisions"] == []
    assert observed["audit"] == []
    assert observed["resume_outcomes"] == []
    ledger = observed["ledger"]
    assert len(ledger) == 1
    tenant, principal, action, request_key, execution_id, version, status = ledger[0]
    expected = cast(dict[str, object], manifest["ledger"])
    assert (tenant, principal, action, request_key, version, status) == (
        expected["tenant"],
        expected["principal"],
        expected["action"],
        expected["request_key"],
        expected["action_version"],
        expected["status"],
    )
    assert isinstance(execution_id, str) and execution_id
    assert len(observed["outbox"]) == 1
    assert observed["outbox"][0][2] == manifest["outbox_status"]


def canary_orders(state: dict[str, list[list[object]]]) -> list[object]:
    rows = [row for row in state["orders"] if row[0] == "PO-SCOPE-CANARY"]
    assert len(rows) == 1
    return rows[0]


def _same_key_row(state: dict[str, list[list[object]]]) -> list[object]:
    rows = [row for row in state["orders"] if row[0] == "B-1"]
    assert len(rows) == 1
    return rows[0]


def _insert_same_key_canary(case: Case) -> None:
    with sqlite3.connect(case.fixture.business) as connection:
        connection.execute(
            "INSERT INTO purchase_orders "
            "(id, tenant, scope, status, amount, created_at, version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("B-1", TENANT, "scope-canary", "CANARY_SAME_KEY_SENTINEL", 7, 3, 1),
        )


def _mint_order_canary(case: Case) -> str:
    """Persist a well-formed record for the same key in another definition.

    This bypasses the issuer deliberately: the resolver must still refuse the
    Budget path because the record's exact definition is the order type.
    """
    record = new_locator_record(
        namespace_id=NAMESPACE,
        issuer_id=case.issuer_id,
        lineage=LINEAGE,
        audience=case.audience,
        target=LocatorTarget(
            kind="object",
            definition_identity=wiring.ORDER_KEY.identity,
            definition_version=wiring.ORDER_KEY.version,
            host_namespace=HOST_NAMESPACE,
            tenant=TENANT,
            canonical_key="B-1",
            scope="scope-canary",
            observed_revision=1,
        ),
        pin_reference=PIN_REFERENCE,
    )
    store = SQLiteDurableLocatorStore(
        case.store_path, namespace_id=NAMESPACE, trust_root=TRUST_ROOT
    )
    return store.persist(record, f"canary-{uuid.uuid4().hex}")


def _positive(
    case: Case, *, orders: tuple[tuple[object, ...], ...] = EXPECTED_ORDERS
) -> tuple[_Issued, dict[str, object]]:
    manifest_path = _write_manifest(case, manifest_for(case, orders=orders))
    initial = _snapshot(case, None)
    issued = issue_locator(case, "workflow-budget-process")
    after_issue = _snapshot(case, issued.locator)
    assert after_issue["business_digest"] == initial["business_digest"]
    assert after_issue["observe"] == initial["observe"]
    _assert_record_matches(after_issue["record"], _read_manifest(manifest_path))

    invoked = invoke_worker(
        case,
        locator=issued.locator,
        old_locator=None,
        old_order_handle=None,
        probe=True,
    )
    resolver_pid = invoked["pid"]
    assert isinstance(resolver_pid, int) and resolver_pid != issued.pid
    reply = cast(dict[str, object], invoked["reply"])
    assert reply["outcome"] == "committed"
    body = cast(dict[str, object], reply["body"])
    assert body["status"] == "COMMITTED"
    assert body["deduplicated"] is False
    assert body["request_key"] == wiring.REQUEST_KEY
    assert wiring.RESERVE_KEY.identity in cast(list[object], body["children"])
    committed = cast(list[object], body["committed"])
    written = {
        (cast(dict[str, object], item)["resource"], cast(dict[str, object], item)["key"])
        for item in committed
    }
    manifest = _read_manifest(manifest_path)
    expected_writes = cast(list[list[str]], manifest["expected_writes"])
    assert sorted(written) == sorted(tuple(item) for item in expected_writes)

    probe = cast(dict[str, object], invoked["probe"])
    assert probe["outcome"] == "resolved"
    assert probe["definition_identity"] == wiring.BUDGET_KEY.identity
    assert probe["definition_version"] == wiring.BUDGET_KEY.version
    assert probe["key"] == "B-1"
    assert probe["revision"] == 1
    assert probe["scope"] == SCOPE
    assert probe["values"] == {"ceiling": 1_000_000, "reserved": 0}

    final = _snapshot(case, issued.locator)
    observed = cast(dict[str, list[list[object]]], final["observe"])
    assert_positive_observation(observed, manifest)
    _assert_record_matches(final["record"], manifest)
    assert canary_orders(observed) == [
        "PO-SCOPE-CANARY",
        TENANT,
        "scope-canary",
        "CANARY_SCOPE_SENTINEL",
        11,
        1,
    ]
    return issued, invoked


@pytest.fixture()
def lane() -> Iterator[Path]:
    root = _LANE / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    try:
        yield root
    finally:
        for _ in range(20):
            gc.collect()
            shutil.rmtree(root, ignore_errors=True)
            if not root.exists():
                break
            time.sleep(0.05)


def test_configured_host_in_a_new_process_commits_the_pinned_action(lane: Path) -> None:
    case = prepare_case(lane / "same-host")
    issued, invoked = _positive(case)

    encoded = json.dumps(invoked)
    assert issued.locator not in encoded
    for secret in (ISSUER_CREDENTIAL, RESOLVER_CREDENTIAL):
        assert secret not in encoded


def test_separately_enrolled_host_in_a_new_process_commits_the_pinned_action(
    lane: Path,
) -> None:
    case = prepare_case(
        lane / "other-host",
        issuer_id=ISSUER_B,
        issuer_credential=ISSUER_B_CREDENTIAL,
        resolver_id=RESOLVER_B,
        resolver_credential=RESOLVER_B_CREDENTIAL,
    )
    manifest = manifest_for(case)
    assert manifest["issuer_id"] == ISSUER_B
    assert manifest["audience"] == RESOLVER_B

    issued, invoked = _positive(case)
    assert issued.pid != cast(int, invoked["pid"])
    encoded = json.dumps(invoked)
    assert issued.locator not in encoded
    for secret in (
        ISSUER_B_CREDENTIAL,
        RESOLVER_B_CREDENTIAL,
        ISSUER_CREDENTIAL,
        RESOLVER_CREDENTIAL,
    ):
        assert secret not in encoded


def test_same_key_canary_in_another_type_is_not_retargeted(lane: Path) -> None:
    case = prepare_case(lane / "same-key-canary")
    _insert_same_key_canary(case)
    orders = tuple(sorted((*EXPECTED_ORDERS, _SAME_KEY_CANARY)))

    issued, _invoked = _positive(case, orders=orders)
    after_positive = _snapshot(case, issued.locator)
    observed = cast(dict[str, list[list[object]]], after_positive["observe"])
    assert _same_key_row(observed) == list(_SAME_KEY_CANARY)

    canary_locator = _mint_order_canary(case)
    before = _snapshot(case, issued.locator)
    probe = _probe(case, canary_locator)
    after = _snapshot(case, issued.locator)
    assert probe == {"outcome": "refused", "reason": "target"}
    assert after == before
    observed = cast(dict[str, list[list[object]]], after["observe"])
    assert _same_key_row(observed) == list(_SAME_KEY_CANARY)


def _mutate(case: Case, vector: str, issued: _Issued) -> None:
    if vector == "stale_revision":
        with sqlite3.connect(case.fixture.business) as connection:
            connection.execute(
                "UPDATE budgets SET version = version + 1 WHERE tenant = ? AND id = 'B-1'",
                (TENANT,),
            )
        return
    if vector == "retired_key":
        HostKeyRegistry(make_raw_provider(case.fixture), (wiring.BUDGET_KEY,)).retire(
            KeyEntry(wiring.BUDGET_KEY, TENANT, "B-1"), expected_revision=1
        )
        return
    if vector == "tampered_canary":
        with sqlite3.connect(case.store_path) as connection:
            row = connection.execute(
                "SELECT payload FROM durable_locator_record WHERE record_id = ?",
                (issued.locator,),
            ).fetchone()
            assert row is not None
            payload = str(row[0]).replace(
                '"canonical_key":"B-1"', '"canonical_key":"PO-SCOPE-CANARY"'
            )
            assert payload != row[0]
            connection.execute(
                "UPDATE durable_locator_record SET payload = ? WHERE record_id = ?",
                (payload, issued.locator),
            )


def _negative(case: Case, vector: str) -> None:
    issued = issue_locator(case, f"workflow-{vector}")
    _mutate(case, vector, issued)
    before = _snapshot(case, issued.locator)

    if vector in ("host_not_enrolled", "wrong_audience"):
        attempt = _probe(case, issued.locator)
        expected: dict[str, object] = {"outcome": "refused", "reason": "trust"}
    elif vector == "other_tenant":
        attempt = _probe(
            case,
            issued.locator,
            subject="tenant-b-requester",
            tenant=database.FOREIGN_TENANT,
        )
        expected = {"outcome": "refused", "reason": "tenant"}
    elif vector == "other_scope":
        attempt = _probe(case, issued.locator, subject=WRONG_SCOPE)
        expected = {"outcome": "refused", "reason": "authority"}
    elif vector == "stale_revision":
        invoked = invoke_worker(
            case,
            locator=issued.locator,
            old_locator=None,
            old_order_handle=None,
            probe=True,
        )
        attempt = cast(dict[str, object], invoked["reply"])
        assert cast(dict[str, object], invoked["probe"])["outcome"] == "stale"
        expected = {"outcome": "refused"}
    elif vector == "retired_key":
        invoked = invoke_worker(
            case,
            locator=issued.locator,
            old_locator=None,
            old_order_handle=None,
            probe=True,
        )
        attempt = cast(dict[str, object], invoked["reply"])
        assert cast(dict[str, object], invoked["probe"]) == {
            "outcome": "refused",
            "reason": "target",
        }
        expected = {"outcome": "refused"}
    elif vector == "tampered_canary":
        attempt = _probe(case, issued.locator)
        expected = {"outcome": "refused", "reason": "record"}
    elif vector == "retarget_definition":
        attempt = _probe(case, issued.locator, expected_definition="order")
        expected = {"outcome": "refused", "reason": "definition"}
    elif vector == "old_order_handle":
        invoked = invoke_worker(
            case,
            locator=issued.locator,
            old_locator=None,
            old_order_handle=issued.order_handle,
            probe=False,
        )
        attempt = cast(dict[str, object], invoked["reply"])
        expected = {"outcome": "refused"}
    elif vector == "handle_as_locator":
        invoked = invoke_worker(
            case,
            locator=None,
            old_locator=issued.budget_handle,
            old_order_handle=None,
            probe=False,
        )
        attempt = cast(dict[str, object], invoked["reply"])
        expected = {"outcome": "refused"}
    else:
        raise AssertionError(f"unknown vector {vector}")

    after = _snapshot(case, issued.locator)
    assert after == before
    assert attempt["outcome"] == expected["outcome"]
    if "reason" in expected:
        assert attempt["reason"] == expected["reason"]
    texts = attempt.get("texts")
    if isinstance(texts, list):
        text = " ".join(str(item) for item in cast(list[object], texts))
        for canary in (issued.locator, PIN_REFERENCE, "B-1", "PO-1", "CANARY_SCOPE_SENTINEL"):
            assert canary not in text
    observed = cast(dict[str, list[list[object]]], after["observe"])
    assert observed["ledger"] == []
    assert observed["outbox"] == []
    assert canary_orders(observed) == [
        "PO-SCOPE-CANARY",
        TENANT,
        "scope-canary",
        "CANARY_SCOPE_SENTINEL",
        11,
        1,
    ]


@pytest.mark.parametrize(
    "vector",
    (
        "host_not_enrolled",
        "wrong_audience",
        "other_tenant",
        "other_scope",
        "stale_revision",
        "retired_key",
        "tampered_canary",
        "retarget_definition",
        "old_order_handle",
        "handle_as_locator",
    ),
)
def test_refusal_across_process_boundary_writes_nothing(lane: Path, vector: str) -> None:
    root = lane / vector
    if vector == "host_not_enrolled":
        case = prepare_case(
            root,
            enroll_resolver=False,
            resolver_credential=UNENROLLED_CREDENTIAL,
        )
    elif vector == "wrong_audience":
        case = prepare_case(root, resolver_audience="other-audience")
    else:
        case = prepare_case(root)
    _negative(case, vector)
