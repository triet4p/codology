"""Function-only evidence for the governed Inbox active set.

Four domain/layout fixtures exercise the shared gate and executor through one
read-only Function: exact dependency, live continuation, fail-closed refusal,
direct/Function authority separation and opaque cursor isolation. An observer
on a separate read-only connection supplies every expected page.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import sqlite3
from contextlib import ExitStack
from pathlib import Path
from typing import cast

import pytest
from function_active_support import (
    APPROVED,
    DOMAIN_LAYOUTS,
    PENDING,
    ROOT,
    VECTORS,
    Failing,
    Provider,
    Spy,
    binding_provider,
    corrupt_state,
    delete_state,
    function_refs_case,
    invoke,
    leak_tokens,
    observe,
    page_case,
    reads_with,
    record,
    refusal_case,
    retire,
    shared_gate_case,
    walk,
)

from codology.adapters.sqlite.set_read import SQLiteSetReadDriver
from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.authority.keys import HostKeyRegistry
from codology.host.read.function_set_read import FunctionSetReadSession
from examples.domain_read.fixture import queue_fixture
from examples.domain_read.manifest import load_manifest
from examples.domain_read.request import PROJECTION, queue_request


def _run(domain: str, layout: str, tmp_path: Path, stack: ExitStack) -> None:
    fixture = stack.enter_context(queue_fixture(domain, layout, tmp_path / "main"))
    expected = load_manifest().domain(domain).expected
    initial = observe(fixture)
    first_keys = tuple(row.key for row in initial.active(PENDING)[:2])
    count = len(initial.active(PENDING))
    record(
        fixture,
        "F1.oracle_locked_before_calls",
        expected={"keys": list(expected.first_page), "count": expected.count},
        observed={"keys": first_keys, "count": count},
        observer_digest=initial.digest(),
        verdict=(
            "PASS"
            if first_keys == tuple(expected.first_page) and count == expected.count
            else "FAIL"
        ),
    )
    page_case(fixture, "F1.first_page")
    shared_gate_case(fixture, "F1.shared_gate_admission")
    function_refs_case(fixture, "F1.function_row_resolves_exact")
    walk(fixture, "F1.function_keyset_walk")
    page_case(fixture, "F1.global_tie_order", status=APPROVED, function=False)

    continuation = stack.enter_context(queue_fixture(domain, layout, tmp_path / "continuation"))
    first = invoke(continuation)
    assert first.next_cursor is not None
    unreturned = observe(continuation).active(PENDING)[2]
    retire(continuation, unreturned.identity, unreturned.key)
    page_case(
        continuation,
        "F1.continuation_after_live_retire",
        cursor=first.next_cursor,
        after_key=first.rows[-1].key,
    )

    refs = stack.enter_context(queue_fixture(domain, layout, tmp_path / "refs"))
    by_key = {item.key: item for item in refs.materialize(queue_request(limit=10)).objects}
    target = observe(refs).active(PENDING)[0]
    retire(refs, target.identity, target.key)
    stale = by_key[target.key]
    active_key = next(row.key for row in observe(refs).active(PENDING) if row.key != target.key)
    live = by_key[active_key]
    try:
        refs.resolve(stale.ref, stale.identity.definition)
        retired_result = "resolved"
    except CodologyError:
        retired_result = "refused"
    resolved = refs.resolve(live.ref, live.identity.definition)
    expected_refs = {
        "retired": "refused",
        "active": [live.identity.definition.identity, live.identity.tenant, live.identity.value],
        "active_revision": live.revision,
    }
    observed_refs = {
        "retired": retired_result,
        "active": [resolved.definition.identity, resolved.tenant, resolved.key],
        "active_revision": resolved.revision,
    }
    record(
        refs,
        "F1.issued_refs_retired_and_active_exact",
        expected=expected_refs,
        observed=observed_refs,
        observer_digest=observe(refs).digest(),
        verdict="PASS" if expected_refs == observed_refs else "FAIL",
    )

    terminal = stack.enter_context(queue_fixture(domain, layout, tmp_path / "terminal"))
    for row in observe(terminal).active(PENDING):
        retire(terminal, row.identity, row.key)
    page_case(terminal, "F1.all_retired_empty")

    tokens = leak_tokens(fixture)
    missing = stack.enter_context(queue_fixture(domain, layout, tmp_path / "missing"))
    missing_key = observe(missing).active(PENDING)[1].key
    missing_identity = next(row.identity for row in observe(missing).rows if row.key == missing_key)
    delete_state(missing, missing_identity, missing_key)
    refusal_case(
        missing,
        "F2.missing_lifecycle_record",
        lambda: invoke(missing),
        leak_tokens=tokens,
        no_fetch=False,
    )

    corrupt = stack.enter_context(queue_fixture(domain, layout, tmp_path / "corrupt"))
    corrupt_key = observe(corrupt).active(PENDING)[1].key
    corrupt_identity = next(row.identity for row in observe(corrupt).rows if row.key == corrupt_key)
    corrupt_state(corrupt, corrupt_identity, corrupt_key)
    refusal_case(
        corrupt,
        "F2.invalid_lifecycle_record",
        lambda: invoke(corrupt),
        leak_tokens=tokens,
        no_fetch=False,
    )

    misbound_key = stack.enter_context(queue_fixture(domain, layout, tmp_path / "misbound-key"))
    foreign_path = tmp_path / "foreign-key.sqlite3"
    shutil.copyfile(misbound_key.database, foreign_path)
    original_registry = misbound_key.host.keys
    object.__setattr__(
        misbound_key.host,
        "keys",
        HostKeyRegistry(binding_provider(misbound_key, foreign_path), misbound_key.member_keys),
    )
    refusal_case(
        misbound_key,
        "F2.registry_storage_mismatch",
        lambda: invoke(misbound_key),
        leak_tokens=tokens,
        no_fetch=False,
    )
    object.__setattr__(misbound_key.host, "keys", original_registry)

    misbound_store = stack.enter_context(queue_fixture(domain, layout, tmp_path / "misbound-store"))
    foreign_store = tmp_path / "foreign-store.sqlite3"
    shutil.copyfile(misbound_store.database, foreign_store)
    binding = object.__getattribute__(misbound_store.provider.driver, "_binding")
    bad_driver = SQLiteSetReadDriver(
        database=foreign_store, connection=sqlite3.connect(foreign_store), binding=binding
    )
    bad_provider = Provider(bad_driver)
    refusal_case(
        misbound_store,
        "F2.provider_storage_mismatch",
        lambda: invoke(misbound_store, reads=reads_with(misbound_store, provider=bad_provider)),
        leak_tokens=tokens,
    )

    revoked = stack.enter_context(queue_fixture(domain, layout, tmp_path / "revoked"))
    revoked_principal = revoked.principal()
    revoked_cursor = cast(str, invoke(revoked).next_cursor)
    member_identity = revoked.member_keys[0].identity
    for row in revoked.spec.rows:
        if row.member == member_identity:
            retire(revoked, row.member, row.key, row.tenant or revoked.spec.tenant)
    revoked.revoke("query", member_identity, "read")
    refusal_case(
        revoked,
        "F2.member_revoke_continuation",
        lambda: invoke(revoked, revoked_cursor, principal=revoked_principal),
        leak_tokens=tokens,
    )

    denied = stack.enter_context(queue_fixture(domain, layout, tmp_path / "function-denied"))
    denied_principal = denied.principal()
    denied.revoke("function", denied.function.identity, "invoke")
    direct_page = denied.read(queue_request())
    refusal_case(
        denied,
        "F2.function_denied_direct_allowed",
        lambda: invoke(denied, principal=denied_principal),
        leak_tokens=tokens,
    )
    expected_allowed = {
        "direct_rows": True,
        "count": len(observe(denied).active(PENDING)),
    }
    observed_allowed = {"direct_rows": bool(direct_page.rows), "count": direct_page.count}
    record(
        denied,
        "F2.direct_remains_allowed",
        expected=expected_allowed,
        observed=observed_allowed,
        observer_digest=observe(denied).digest(),
        verdict="PASS" if expected_allowed == observed_allowed else "FAIL",
    )

    separation = stack.enter_context(queue_fixture(domain, layout, tmp_path / "separation"))
    direct_cursor = cast(str, separation.read(queue_request()).next_cursor)
    function_cursor = cast(str, invoke(separation).next_cursor)
    refusal_case(
        separation,
        "F2.function_cursor_rejected_by_direct",
        lambda: separation.read(queue_request(function_cursor)),
        code=ErrorCode.UNAVAILABLE.value,
        phase=ErrorPhase.READ.value,
    )
    separation_principal = separation.principal()
    refusal_case(
        separation,
        "F2.direct_cursor_rejected_by_function",
        lambda: invoke(separation, direct_cursor, principal=separation_principal),
        leak_tokens=tokens,
    )

    other_domain = "library" if domain == "procurement_finance" else "procurement_finance"
    other = stack.enter_context(queue_fixture(other_domain, layout, tmp_path / "other-domain"))
    foreign_cursor = cast(str, invoke(other).next_cursor)
    refusal_case(
        fixture,
        "F2.cross_domain_cursor_refused",
        lambda: invoke(fixture, foreign_cursor, principal=fixture.principal()),
        leak_tokens=tokens,
    )

    failing = stack.enter_context(queue_fixture(domain, layout, tmp_path / "provider-failure"))
    failing_provider = Failing()
    refusal_case(
        failing,
        "F2.provider_failure_no_partial",
        lambda: invoke(failing, reads=reads_with(failing, provider=failing_provider)),
        leak_tokens=tokens,
    )
    record(
        failing,
        "F2.provider_failure_fetch_attempted",
        expected={"attempts": 1, "inner_calls": 0},
        observed={"attempts": failing_provider.calls, "inner_calls": failing.provider_calls},
        observer_digest=observe(failing).digest(),
        verdict="PASS" if failing_provider.calls == 1 and failing.provider_calls == 0 else "FAIL",
    )

    wrong_dependency = reads_with(
        fixture, dependency=fixture.member_keys[0], provider=Spy(fixture.provider)
    )
    refusal_case(
        fixture,
        "F2.undeclared_dependency_refused",
        lambda: invoke(fixture, reads=wrong_dependency),
        leak_tokens=tokens,
    )
    wrong_function = reads_with(
        fixture, function=fixture.member_keys[0], provider=Spy(fixture.provider)
    )
    refusal_case(
        fixture,
        "F2.wrong_function_pin_refused",
        lambda: invoke(fixture, reads=wrong_function),
        leak_tokens=tokens,
    )

    raw = stack.enter_context(queue_fixture(domain, layout, tmp_path / "raw-request"))
    entitlement = raw.reads.prepare(raw.function, f"{raw.function.identity}.invoke")
    session = FunctionSetReadSession(
        raw.reads,
        entitlement.principal,
        entitlement,
        function=raw.function,
        dependency=raw.composition,
    )
    try:
        refusal_case(
            raw,
            "F2.raw_request_refused_before_fetch",
            lambda: session.read_set({"projection": list(PROJECTION)}),
            leak_tokens=tokens,
        )
    finally:
        session.close()

    closing_session = stack.enter_context(queue_fixture(domain, layout, tmp_path / "session-close"))
    invoke(closing_session)
    closing_key = observe(closing_session).active(PENDING)[1].key
    closing_identity = next(
        row.identity for row in observe(closing_session).rows if row.key == closing_key
    )
    delete_state(closing_session, closing_identity, closing_key)
    refusal_case(
        closing_session,
        "F2.session_error_closes",
        lambda: invoke(closing_session),
        leak_tokens=tokens,
        no_fetch=False,
    )
    record(
        closing_session,
        "F2.session_closed_error",
        expected={"outcomes": ["completed", "error"]},
        observed={"outcomes": closing_session.observer.closed},
        observer_digest=observe(closing_session).digest(),
        verdict="PASS" if closing_session.observer.closed == ["completed", "error"] else "FAIL",
    )


def _report(domain: str, layout: str, vectors: list[dict[str, object]]) -> dict[str, object]:
    source_files = (
        "src/codology/read/set_read_contract.py",
        "src/codology/host/read/set_read_gate.py",
        "src/codology/host/read/set_read_query.py",
        "src/codology/host/read/function_set_read.py",
        "src/codology/host/read/function_call.py",
        "src/codology/adapters/sqlite/set_read.py",
        "src/codology/adapters/sqlite/set_read_active.py",
        "src/codology/host/authority/keys.py",
        "examples/domain_read/fixture.py",
    )
    hashes = {path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in source_files}
    members = load_manifest().domain(domain).members
    return {
        "task_id": "S24-T03",
        "attempt_id": "T03-A1",
        "revision": {
            "source_revision": os.environ.get("CODOLOGY_SOURCE_REVISION", "unspecified"),
            "source_sha256": hashes,
        },
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "mode": "uv offline editable, real host/adapter gates",
        },
        "fixture": {
            "domain": domain,
            "layout": layout,
            "manifest_sha256": hashlib.sha256(
                (ROOT / "examples/domain_read/manifest.json").read_bytes()
            ).hexdigest(),
            "members": [[member.key.identity, member.key.version] for member in members],
            "observer": "separate mode=ro connection with query_only",
        },
        "vectors": vectors,
        "summary": {
            "evaluated": len(vectors),
            "passed": sum(item["verdict"] == "PASS" for item in vectors),
            "failed": sum(item["verdict"] == "FAIL" for item in vectors),
        },
    }


@pytest.mark.parametrize(
    ("domain", "layout"), DOMAIN_LAYOUTS, ids=["-".join(pair) for pair in DOMAIN_LAYOUTS]
)
def test_function_read_only_active_set(domain: str, layout: str, tmp_path: Path) -> None:
    VECTORS.clear()
    with ExitStack() as stack:
        _run(domain, layout, tmp_path, stack)
    report = _report(domain, layout, list(VECTORS))
    output = Path(
        os.environ.get(
            "CODOLOGY_T03_REPORT",
            str(
                ROOT / f"artifacts/sprint-24/t03-function-active-set-report-{domain}-{layout}.json"
            ),
        )
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    failures = [item for item in VECTORS if item["verdict"] != "PASS"]
    assert not failures, f"{domain}/{layout}: {failures}"


__all__: tuple[str, ...] = ()
