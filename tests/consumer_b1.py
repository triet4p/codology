"""The unchanged consumer flow run against each declared compatibility combination.

This is the fixed application whose digest is recorded by the cross-version
rehearsal. It pins one exact logical contract and reports typed query, count,
cursor, explicit/discovered traversal, ref resolve, Function I/O, Action result
and redacted refusals as JSON. The contract, host wiring and SQLite fixture live
in ``consumer_contract`` beside this file.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import cast

import codology
from codology import (
    Comparison,
    InvalidCursor,
    OrderBy,
    Principal,
    ReadDenied,
    ReadGrant,
    call_function,
    query,
)
from codology.actions.engine import ScopedEngineProvider, invoke
from codology.adapters.sqlite.provider import SQLiteProvider
from codology.adapters.value_codec import CodecBindingError
from codology.host.read.function_call import FunctionCallDenied
from codology.read.function_read import FunctionReads
from codology.read.query import VersionedRef
from codology.read.schema import FieldValueRejected

from .consumer_contract import (
    CANARY,
    OTHER_TENANT,
    OWNER,
    OWNER_READ,
    RECORD,
    RECORD_READ,
    RECOUNT,
    RECOUNT_INVOKE,
    SCOPE,
    SESSION,
    SUMMARY_INVOKE,
    TAG,
    TAG_READ,
    TENANT,
    ConsumerAuthority,
    Context,
    Record,
    Tag,
    action_report,
    bindings,
    context,
    grant_for,
    policy_for,
    principal_for,
    provenance_of,
    raw_rows,
    refusal,
    route_report,
    typed_row,
)


def _c08(value_holder: str, database: Path) -> dict[str, object]:
    """Exercise one shared validator through the query and Function consumers."""
    report: dict[str, object] = {"source": value_holder}
    try:
        host = context(database, "v1")
        report["shared_validator"] = (
            host.codec.fields["rate"].validator is host.codec.fields["ceiling"].validator
        )
        try:
            host.page()
            report["query"] = {"refused": False}
        except (FieldValueRejected, ReadDenied, CodecBindingError) as exc:
            report["query"] = refusal(exc)
        try:
            report["function"] = {"value": host.summary()}
        except (FunctionCallDenied, FieldValueRejected, ReadDenied) as exc:
            report["function"] = refusal(exc)
    except (FieldValueRejected, CodecBindingError) as exc:
        report["binding"] = refusal(exc)
    return report


def _invalid_input(database: Path, mapping: str) -> dict[str, object]:
    """Invalid typed input must refuse before provider work and stay redacted."""
    host = context(database, mapping)
    canary = Decimal("1.234")
    try:
        query(
            provider=host.provider,
            principal=host.authority.principal,
            grant=host.authority.grants[RECORD],
            from_=RECORD,
            target=Record,
            order=OrderBy("label"),
            predicate=Comparison("rate", "==", canary),
            limit=2,
            policy=host.authority.policies[RECORD],
        )
    except (FieldValueRejected, ReadDenied) as exc:
        return {
            "refused": True,
            "type": type(exc).__name__,
            "message": str(exc),
            "canary_in_message": "1.234" in str(exc),
        }
    return {"refused": False}


def run(profile: Mapping[str, object]) -> dict[str, object]:
    """Run the unchanged consumer over one profile and return its report."""
    report: dict[str, object] = {"provenance": provenance_of(), "revision": profile["revision"]}
    expected = profile.get("expected_version")
    report["version_ok"] = expected is None or codology.__version__ == expected
    database = Path(cast(str, profile["database"]))
    mapping = cast(str, profile["mapping"])
    served = cast(str, profile.get("served_definition", RECORD.version))
    mode = cast(str, profile.get("mode", "full"))

    if served != RECORD.version:
        # A host that serves another definition revision must not be adapted to:
        # both the typed boundary and the raw query gate refuse the pinned read.
        try:
            context(database, mapping, definition_version=served)
            report["host_binding"] = {"refused": False}
        except (CodecBindingError, FieldValueRejected, TypeError, ValueError) as exc:
            report["host_binding"] = refusal(exc)
        raw = SQLiteProvider(database, SESSION, bindings(mapping, definition_version=served))
        principal = principal_for(RECORD_READ)
        try:
            query(
                provider=raw,
                principal=principal,
                grant=grant_for(principal, RECORD),
                from_=RECORD,
                target=Record,
                order=OrderBy("label"),
                limit=2,
            )
            report["raw_query"] = {"refused": False}
        except (ReadDenied, ValueError) as exc:
            report["raw_query"] = refusal(exc)
        report["contract"] = f"{RECORD.identity}@{RECORD.version}"
        report["served"] = served
        return report

    host = context(database, mapping)

    first = host.page()
    second = host.page(cursor=first.next_cursor) if first.next_cursor else None
    report["query"] = {
        "keys": [row.key for row in first.rows],
        "count": first.count,
        "has_cursor": first.next_cursor is not None,
        "cursor": first.next_cursor,
        "typed": [typed_row(row) for row in first.rows],
        "next_keys": [row.key for row in second.rows] if second is not None else [],
        "next_count": second.count if second is not None else None,
    }
    if mode == "full":
        report["explicit"] = route_report(host.explicit())
        report["discovered"] = route_report(host.discovered())
        report["function"] = {"value": host.summary()}
        ref = first.rows[0].as_ref()
        report["resolve"] = {"row": host.resolve(ref)}
        report["same_key_other_tenant"] = _cross_tenant(database, mapping)
        report["denied"] = _denied(host)
        report["c08"] = {
            "rate": _c08("rate", Path(cast(str, profile["c08_rate"]))),
            "ceiling": _c08("ceiling", Path(cast(str, profile["c08_ceiling"]))),
            "input": _invalid_input(database, mapping),
        }
        report["remap"] = _remap(profile, host, ref)
        report["revoked"] = _revoked(host, ref, first.next_cursor)
        report["action"] = _action(host, ref)
        report["requery"] = _requery(database, mapping)
    if mode == "cursor":
        legacy = cast(str, profile["cursor"])
        try:
            continued = host.page(cursor=legacy)
            report["cursor"] = {
                "refused": False,
                "keys": [row.key for row in continued.rows],
                "count": continued.count,
            }
        except InvalidCursor as exc:
            report["cursor"] = refusal(exc)
    return report


def _cross_tenant(database: Path, mapping: str) -> dict[str, object]:
    """A ref from another tenant or type never retargets an authorized read."""
    other = Principal("consumer", OTHER_TENANT, frozenset({RECORD_READ, TAG_READ}))
    raw = SQLiteProvider(database, SESSION, bindings(mapping))
    other_page = query(
        provider=raw,
        principal=other,
        grant=ReadGrant("consumer", RECORD, OTHER_TENANT, (SCOPE,), RECORD_READ),
        from_=RECORD,
        target=Record,
        order=OrderBy("label"),
        limit=2,
        count_requested=True,
    )
    foreign_ref = other_page.rows[0].as_ref()
    local = Principal("consumer", TENANT, frozenset({RECORD_READ, TAG_READ}))
    local_grant = ReadGrant("consumer", RECORD, TENANT, (SCOPE,), RECORD_READ)
    resolved_foreign = raw.resolve(foreign_ref, local_grant)
    tag_page = query(
        provider=raw,
        principal=local,
        grant=ReadGrant("consumer", TAG, TENANT, (SCOPE,), TAG_READ),
        from_=TAG,
        target=Tag,
        order=OrderBy("rank"),
        limit=2,
    )
    tag_ref = tag_page.rows[0].as_ref() if tag_page.rows else None
    resolved_wrong_type = raw.resolve(tag_ref, local_grant) if tag_ref is not None else "absent"
    local_page = query(
        provider=raw,
        principal=local,
        grant=local_grant,
        from_=RECORD,
        target=Record,
        order=OrderBy("label"),
        limit=10,
        count_requested=True,
    )
    return {
        "other_keys": [row.key for row in other_page.rows],
        "other_label": other_page.rows[0].values.get("label") if other_page.rows else None,
        "local_label": local_page.rows[0].values.get("label") if local_page.rows else None,
        "foreign_ref_resolved": resolved_foreign is not None,
        "wrong_type_resolved": resolved_wrong_type is not None,
        "canary_in_local_read": any(
            CANARY in str(value) for row in local_page.rows for value in row.values.values()
        ),
    }


def _denied(host: Context) -> dict[str, object]:
    """A principal that was never granted read or invoke authority is refused."""
    denied = principal_for()
    denied_grants = {
        definition: grant_for(denied, definition) for definition in (RECORD, OWNER, TAG)
    }
    denied_policies = {
        definition: policy_for(denied, definition) for definition in (RECORD, OWNER, TAG)
    }
    denied_authority = ConsumerAuthority(denied, denied_grants, denied_policies)
    refused: dict[str, object] = {}
    try:
        query(
            provider=host.provider,
            principal=denied,
            grant=denied_grants[RECORD],
            from_=RECORD,
            target=Record,
            order=OrderBy("label"),
            limit=2,
        )
        refused["query"] = {"refused": False}
    except ReadDenied as exc:
        refused["query"] = refusal(exc)
    try:
        call_function(
            published=host.published,
            bound=host.bound,
            linked=host.linked,
            principal=denied,
            contract=host.contract,
            parameters={},
            reads=FunctionReads(provider=host.provider, authority=denied_authority),
        )
        refused["function"] = {"refused": False}
    except FunctionCallDenied as exc:
        refused["function"] = refusal(exc)
    result = invoke(
        linked=host.linked,
        action=RECOUNT,
        bound=host.action,
        provider=cast(ScopedEngineProvider, host.provider),
        principal=denied,
        grants=denied_grants,
        parameters={"record": _first_ref(host), "delta": 10},
    )
    refused["action"] = action_report(result)
    return refused


def _revoked(host: Context, ref: VersionedRef[object], cursor: str | None) -> dict[str, object]:
    """Withdraw live permissions, prove refusals, then re-grant and re-query."""
    before = raw_rows(host.database, mapping=host.mapping)
    host.authority.withdraw(frozenset({RECORD_READ, OWNER_READ, TAG_READ}))
    report: dict[str, object] = {}
    try:
        host.page()
        report["query"] = {"refused": False}
    except ReadDenied as exc:
        report["query"] = refusal(exc)
    try:
        host.summary()
        report["function"] = {"refused": False}
    except FunctionCallDenied as exc:
        report["function"] = refusal(exc)
    try:
        host.explicit()
        report["route"] = {"refused": False}
    except PermissionError as exc:
        report["route"] = refusal(exc)
    resolve = invoke(
        linked=host.linked,
        action=RECOUNT,
        bound=host.action,
        provider=cast(ScopedEngineProvider, host.provider),
        principal=host.authority.principal,
        grants=host.authority.grants,
        parameters={"record": ref, "delta": 10},
    )
    report["resolve"] = action_report(resolve)
    if cursor is not None:
        try:
            host.page(cursor=cursor)
            report["cursor"] = {"refused": False}
        except (ReadDenied, InvalidCursor) as exc:
            report["cursor"] = refusal(exc)
    host.authority.withdraw(frozenset({SUMMARY_INVOKE, RECOUNT_INVOKE}))
    action = invoke(
        linked=host.linked,
        action=RECOUNT,
        bound=host.action,
        provider=cast(ScopedEngineProvider, host.provider),
        principal=host.authority.principal,
        grants=host.authority.grants,
        parameters={"record": ref, "delta": 10},
    )
    report["action"] = action_report(action)
    host.authority.restore()
    requery = host.page(limit=1)
    new_ref = requery.rows[0].as_ref()
    report["requery"] = {
        "key": new_ref.key,
        "resolved": host.resolve(new_ref) is not None,
        "count": requery.count,
    }
    after = raw_rows(host.database, mapping=host.mapping)
    report["state_unchanged"] = before == after
    return report


def _first_ref(host: Context) -> VersionedRef[object]:
    return host.page(limit=1).rows[0].as_ref()


def _remap(
    profile: Mapping[str, object], host: Context, ref: VersionedRef[object]
) -> dict[str, object]:
    """An old in-process ref keeps its logical target across a physical remap."""
    pre = profile.get("pre_remap")
    if not isinstance(pre, dict):
        return {"available": False}
    before = context(Path(cast(str, pre["database"])), cast(str, pre["mapping"]))
    old_page = before.page(limit=2)
    old_ref = old_page.rows[0].as_ref()
    old_cursor = old_page.next_cursor
    resolved = host.resolve(old_ref)
    cursor: dict[str, object]
    if old_cursor is None:
        cursor = {"available": False}
    else:
        try:
            host.page(cursor=old_cursor)
            cursor = {"refused": False}
        except InvalidCursor as exc:
            cursor = refusal(exc)
    return {
        "available": True,
        "old_keys": [row.key for row in old_page.rows],
        "old_typed": typed_row(old_page.rows[0]),
        "resolved": resolved,
        "cursor": cursor,
        "live_ref_unchanged": host.resolve(ref) == resolved,
    }


def _action(host: Context, ref: VersionedRef[object]) -> dict[str, object]:
    """One guarded Action, a replay of its old ref, and an unauthorized attempt."""
    committed = invoke(
        linked=host.linked,
        action=RECOUNT,
        bound=host.action,
        provider=cast(ScopedEngineProvider, host.provider),
        principal=host.authority.principal,
        grants=host.authority.grants,
        parameters={"record": ref, "delta": 10},
    )
    stale = invoke(
        linked=host.linked,
        action=RECOUNT,
        bound=host.action,
        provider=cast(ScopedEngineProvider, host.provider),
        principal=host.authority.principal,
        grants=host.authority.grants,
        parameters={"record": ref, "delta": 10},
    )
    after = host.provider.resolve(ref, host.authority.grants[RECORD])
    return {
        "committed": action_report(committed),
        "stale": action_report(stale),
        "after_revision": None if after is None else after.instance_version,
        "after_total": None if after is None else after.values.get("total"),
    }


def _requery(database: Path, mapping: str) -> dict[str, object]:
    """A fresh authorized query issues a new ref that resolves under live authority."""
    host = context(database, mapping)
    page = host.page(limit=1)
    new_ref = page.rows[0].as_ref()
    return {
        "key": new_ref.key,
        "resolved": host.resolve(new_ref) is not None,
        "count": page.count,
    }


def main() -> None:
    profile_path = Path(sys.argv[1])
    profile = cast(Mapping[str, object], json.loads(profile_path.read_text(encoding="utf-8")))
    print(json.dumps(run(profile), sort_keys=True, default=str))


if __name__ == "__main__":
    main()
