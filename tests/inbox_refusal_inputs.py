"""Redacted refusal vectors from one pinned installed inbox child.

This module runs only inside a child of the non-editable candidate. It uses the
byte-pinned staged application and the independently pinned T02 host catalog.
Each vector owns a fresh fixture, injects one live condition, pauses at an
explicit gate so the parent can take a read-only baseline, then attempts the
refused call. Only coarse error fields, logical page shapes and trace deltas
leave the child: no cursor bytes, physical names, credentials or row values.
"""

from __future__ import annotations

import json
import platform
import sqlite3
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import cast

from inbox_read_closure_inputs import bind, linked_graph, load

from codology.errors import CodologyError
from codology.host.read.function_call import FunctionCallDenied
from codology.read.query import Issuance, VersionedRef, issued_provenance
from codology.read.set_read_compare import ExactStringComparator, UtcInstantComparator
from codology.read.set_read_contract import SetFieldBinding, SetReadDeployment
from examples.domain_read import declarations
from examples.domain_read.consumer import QueueConsumer
from examples.domain_read.fixture import QueueFixture, build
from examples.domain_read.request import queue_request

VECTORS: tuple[str, ...] = (
    "revoked_continuation",
    "function_invoke_denied",
    "mapping_drift",
    "ref_wrong_type",
    "ref_wrong_tenant",
)


def _gate(vector: str) -> None:
    """Publish the injection point, then wait for the parent's explicit release."""
    print(json.dumps({"marker": True, "vector": vector}), flush=True)
    if not sys.stdin.readline():
        raise AssertionError("the parent did not release the refusal gate")


def _tokens(fixture: QueueFixture) -> tuple[str, ...]:
    """Physical and identity names a public refusal must not disclose."""
    spec = fixture.spec
    layout = spec.layouts[fixture.layout]
    names: list[str] = [
        spec.subject,
        spec.tenant,
        spec.other_tenant,
        spec.scope,
        spec.composition_pin,
        spec.function_pin,
        layout.shape_twin,
    ]
    for member in spec.members:
        names.append(member.key.identity)
        table = layout.tables[member.key.identity]
        names.extend((table.table, table.status, table.submitted_at))
    return tuple(dict.fromkeys(names))


def _redacted(exc: BaseException, fixture: QueueFixture) -> bool:
    text = str(exc)
    return all(token not in text for token in _tokens(fixture))


def _error(exc: BaseException, fixture: QueueFixture) -> dict[str, object]:
    result: dict[str, object] = {
        "type": type(exc).__name__,
        "code": None,
        "phase": None,
        "no_page": True,
        "redacted": _redacted(exc, fixture),
    }
    for name in ("code", "phase"):
        value = getattr(exc, name, None)
        if value is not None:
            result[name] = str(value)
    return result


def _refuse(call: Callable[[], object], fixture: QueueFixture) -> dict[str, object]:
    """Report a refusal shape only; a returned page is reduced to a boolean."""
    try:
        call()
    except (CodologyError, FunctionCallDenied) as exc:
        return _error(exc, fixture)
    except Exception as exc:
        return _error(exc, fixture)
    return {
        "type": "unexpected_success",
        "code": None,
        "phase": None,
        "no_page": False,
        "redacted": True,
    }


def _shape(keys: Sequence[str], count: int | None) -> dict[str, object]:
    return {"keys": list(keys), "count": count}


def _origins() -> dict[str, object]:
    package = Path(cast(str, sys.modules["codology"].__file__)).resolve()
    app = Path(declarations.__file__).resolve()
    stage = Path(sys.argv[1]).resolve()
    return {
        "package_from_site_packages": "site-packages" in package.parts,
        "app_from_stage": stage in app.parents,
    }


def _common(
    vector: str,
    fixture: QueueFixture,
    precondition: Mapping[str, object],
    before: Mapping[str, object],
    after: Mapping[str, object],
) -> dict[str, object]:
    return {
        "vector": vector,
        "group": "matrix_refusal",
        "precondition": dict(precondition),
        "provider_delta": cast(int, after["provider_calls"]) - cast(int, before["provider_calls"]),
        "handler_delta": cast(int, after["handler_sessions"])
        - cast(int, before["handler_sessions"]),
        "origins": _origins(),
        "environment": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version},
    }


def _revoked_continuation(
    fixture: QueueFixture, trusted_path: Path, workspace: Path, domain: str, layout: str
) -> dict[str, object]:
    trusted = load(trusted_path)
    bound = bind(fixture, trusted.catalog(), (linked_graph(domain),))
    first = bound.read(queue_request())
    cursor = first.next_cursor
    if cursor is None:
        raise AssertionError("the sound first page did not issue a continuation")
    target = fixture.spec.members[0]
    fixture.revoke("cursor", target.key.identity, "cursor")
    precondition = {
        "first": _shape(tuple(row.key for row in first.rows), first.count),
        "continuation_issued": True,
    }
    before = {"provider_calls": fixture.provider_calls, "handler_sessions": fixture.observer.opened}
    _gate("revoked_continuation")
    observation = _refuse(lambda: bound.read(queue_request(cursor)), fixture)
    after = {"provider_calls": fixture.provider_calls, "handler_sessions": fixture.observer.opened}
    result = _common("revoked_continuation", fixture, precondition, before, after)
    result.update(observation)
    return result


def _function_invoke_denied(
    fixture: QueueFixture, trusted_path: Path, workspace: Path, domain: str, layout: str
) -> dict[str, object]:
    trusted = load(trusted_path)
    bound = bind(fixture, trusted.catalog(), (linked_graph(domain),))
    consumer = QueueConsumer(bound)
    sound = consumer.run(queue_request())
    principal = bound.reads.principal(bound.host.snapshot({}))
    if principal is None:
        raise AssertionError("the sound host must grant the Function principal")
    precondition = {
        "first": _shape(sound.direct.keys, sound.direct.count),
        "function_first": _shape(sound.function.keys, sound.function.count),
        "sound_principal": True,
        "continuation_issued": sound.function.has_cursor,
    }
    fixture.revoke("function", fixture.function.identity, "invoke")
    before_direct = fixture.provider_calls
    direct = bound.read(queue_request())
    direct_delta = fixture.provider_calls - before_direct
    before = {"provider_calls": fixture.provider_calls, "handler_sessions": fixture.observer.opened}
    _gate("function_invoke_denied")
    observation = _refuse(
        lambda: fixture.invoke(principal=principal),
        fixture,
    )
    after = {"provider_calls": fixture.provider_calls, "handler_sessions": fixture.observer.opened}
    result = _common("function_invoke_denied", fixture, precondition, before, after)
    result.update(observation)
    result["direct_allowed"] = _shape(tuple(row.key for row in direct.rows), direct.count)
    result["direct_provider_delta"] = direct_delta
    return result


def _mapping_drift(
    fixture: QueueFixture, trusted_path: Path, workspace: Path, domain: str, layout: str
) -> dict[str, object]:
    trusted = load(trusted_path)
    bound = bind(fixture, trusted.catalog(), (linked_graph(domain),))
    first = bound.read(queue_request())
    cursor = first.next_cursor
    if cursor is None:
        raise AssertionError("the sound first page did not issue a continuation")
    drifted = fixture.deployment.members[0]
    changed = replace(
        drifted,
        fields={
            "status": SetFieldBinding("drifted_status", str, None, ExactStringComparator()),
            "submitted_at": SetFieldBinding(
                "drifted_instant", datetime, "utc", UtcInstantComparator()
            ),
        },
    )
    drifted_query = fixture.query_for(
        deployment=SetReadDeployment(
            fixture.deployment.contract, (changed, *fixture.deployment.members[1:])
        )
    )
    precondition = {
        "first": _shape(tuple(row.key for row in first.rows), first.count),
        "continuation_issued": True,
    }

    before = {"provider_calls": fixture.provider_calls, "handler_sessions": fixture.observer.opened}
    _gate("mapping_drift")
    observation = _refuse(lambda: drifted_query.query(queue_request(cursor)), fixture)
    after = {"provider_calls": fixture.provider_calls, "handler_sessions": fixture.observer.opened}
    result = _common("mapping_drift", fixture, precondition, before, after)
    result.update(observation)
    return result


def _ref_case(
    vector: str,
    fixture: QueueFixture,
    trusted_path: Path,
    workspace: Path,
    domain: str,
    layout: str,
) -> dict[str, object]:
    trusted = load(trusted_path)
    bound = bind(fixture, trusted.catalog(), (linked_graph(domain),))
    consumer = QueueConsumer(bound)
    report = consumer.run(queue_request())
    ref = report.refs[0].ref
    precondition: dict[str, object] = {
        "source_key_issued": True,
        "first": _shape(report.direct.keys, report.direct.count),
    }
    if vector == "ref_wrong_type":
        other = next(
            member.key
            for member in fixture.spec.members
            if member.key.identity != ref.definition.identity
        )
        probe, expected, precondition["target_differs"] = ref, other, True
    else:
        seal = issued_provenance(ref)
        if seal is None or not seal.tenant or not seal.scopes:
            raise AssertionError("the issued ref has no tenant-bound provenance")
        probe = VersionedRef.issue(
            ref.definition,
            ref.key,
            ref.instance_version,
            provenance=Issuance(fixture.spec.other_tenant, seal.scopes),
        )
        expected, precondition["target_differs"] = ref.definition, True
    before = {
        "provider_calls": fixture.provider_calls,
        "handler_sessions": fixture.observer.opened,
    }
    _gate(vector)
    observation = _refuse(lambda: fixture.resolve(probe, expected), fixture)
    after = {
        "provider_calls": fixture.provider_calls,
        "handler_sessions": fixture.observer.opened,
    }
    result = _common(vector, fixture, precondition, before, after)
    result.update(observation)
    return result


def main(argv: Sequence[str] | None = None) -> int:
    """Emit one redacted marker/observation pair per refusal vector."""
    args = list(sys.argv[1:] if argv is None else argv)
    trusted_path, workspace, domain, layout = args
    for vector in VECTORS:
        fixture = build(domain, layout, Path(workspace) / vector)
        try:
            if vector.startswith("ref_"):
                result = _ref_case(
                    vector, fixture, Path(trusted_path), Path(workspace), domain, layout
                )
            else:
                call = {
                    "revoked_continuation": _revoked_continuation,
                    "function_invoke_denied": _function_invoke_denied,
                    "mapping_drift": _mapping_drift,
                }[vector]
                result = call(fixture, Path(trusted_path), Path(workspace), domain, layout)
            print(json.dumps(result, sort_keys=True, default=str), flush=True)
        finally:
            fixture.close()
    return 0
