"""Author, pin/metadata and global-inbox cases for the queue-read matrix."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import cast

from codology import link, load, snapshot
from codology.errors import ErrorCode, ErrorPhase
from codology.host.read.authority import (
    FIELD_ACTION_PREFIX,
    MEMBER_ACTION_PREFIX,
    METADATA_ACTION,
    METADATA_OPERATION,
    HostMetadataGrant,
    HostReadAuthority,
)
from codology.host.read.inspection import inspect_model
from codology.model.linking import InvalidComposition
from codology.model.read_manifest import (
    decode_read_manifest,
    encode_read_manifest,
    pin_read_manifest,
    read_manifest_digest,
    resolve_read_closure,
    resolve_read_manifest,
)
from codology.model.validation import validate_modules
from conformance.queue_read_evidence import (
    capture_refusal,
    oracle_page,
    oracle_seed,
    snapshot_state,
)
from conformance.queue_read_support import (
    EmptyCatalog,
    Entry,
    FailingProvider,
    check,
    edges,
    grant_lab_permission,
    member_keys,
    revoke_lab_permission,
    tokens,
    trace,
    typed_values,
)
from examples.domain_read import declarations
from examples.domain_read.request import PENDING, PROJECTION, queue_request


def author_snapshot(entry: Entry) -> tuple[object, object, str]:
    """Check exact publish edges and the shape-twin refusal before any fetch."""
    fixture, spec = entry.fixture, entry.spec
    domain = fixture.spec.name
    before_authoring = trace(fixture)
    composition = declarations.COMPOSITIONS[domain]
    function = declarations.FUNCTIONS[domain]
    validation = validate_modules(*declarations.groups(domain))
    check(validation.ok, "author declarations did not validate")
    published = snapshot(fixture.linked)
    interface_entry = published.lookup(declarations.ENTRY.identity, declarations.ENTRY.version)
    composition_entry = published.lookup(composition.identity, composition.version)
    function_entry = published.lookup(function.identity, function.version)
    check(
        interface_entry.exported and interface_entry.kind == "Interface", "interface not published"
    )
    members = member_keys(spec)
    membership = composition_entry.composition
    check(membership is not None, "composition membership absent")
    assert membership is not None
    check(
        membership.contract == declarations.ENTRY,
        "composition did not pin the exact contract",
    )
    check(
        frozenset(membership.members) == frozenset(members),
        "composition membership differs from the fixture manifest",
    )
    for key in members:
        member_entry = published.lookup(key.identity, key.version)
        check(member_entry.exported, "a member is not exported")
        check(
            (declarations.ENTRY.identity, declarations.ENTRY.version)
            in edges(member_entry, "implements"),
            "a member lacks exact conformance",
        )
    function_dependency = edges(function_entry, "dependency")
    check(
        (composition.identity, composition.version) in function_dependency,
        "function lacks its exact dependency",
    )
    check(
        trace(fixture) == before_authoring,
        "authoring reached a provider or handler",
    )
    try:
        link(load(*declarations.shape_twin_groups(domain)))
    except InvalidComposition:
        pass
    else:
        raise AssertionError("a shape twin without implements joined a composition")
    expected = {
        "interface": (declarations.ENTRY.identity, declarations.ENTRY.version),
        "members": tuple((key.identity, key.version) for key in members),
        "composition": (composition.identity, composition.version),
        "function_dependency": (composition.identity, composition.version),
    }
    observed = {
        "interface": (interface_entry.identity, interface_entry.version),
        "members": tuple((key.identity, key.version) for key in membership.members),
        "composition": (composition_entry.identity, composition_entry.version),
        "function_dependency": function_dependency,
        "shape_twin": "refused at Link",
        "provider_call_delta": fixture.provider_calls
        - cast(int, before_authoring["provider_calls"]),
    }
    return expected, observed, "publish and shape-twin refusal observed before any business fetch"


def pin_inspect_evolution(entry: Entry) -> tuple[object, object, str]:
    """Check closure bytes, three pin refusals and exact metadata grants."""
    fixture, spec = entry.fixture, entry.spec
    domain = fixture.spec.name
    composition = declarations.COMPOSITIONS[domain]
    pinned = pin_read_manifest(fixture.linked, composition)
    digest = read_manifest_digest(pinned)
    reversed_linked = link(load(*tuple(reversed(declarations.groups(domain)))))
    reversed_digest = read_manifest_digest(pin_read_manifest(reversed_linked, composition))
    check(digest == reversed_digest, "declaration order changed the closure digest")
    resolved = resolve_read_closure(
        cast(str, spec["composition_pin"]), composition, fixture.catalog, fixture.linked
    )
    check(resolved.manifest.root.key == composition, "resolved closure has the wrong root")
    forbidden = tokens(spec, fixture.layout)
    missing = capture_refusal(
        lambda: resolve_read_closure("absent-pin", composition, EmptyCatalog(), fixture.linked),
        forbidden,
    )
    wrong_root = capture_refusal(
        lambda: resolve_read_closure(
            cast(str, spec["composition_pin"]),
            declarations.FUNCTIONS[domain],
            fixture.catalog,
            fixture.linked,
        ),
        forbidden,
    )
    tampered_document = json.loads(encode_read_manifest(pinned))
    tampered_document["interfaces"][0]["digest"] = "sha256:" + "0" * 64
    tampered = decode_read_manifest(json.dumps(tampered_document, sort_keys=True))
    drift = capture_refusal(lambda: resolve_read_manifest(tampered, fixture.linked), forbidden)

    validation = validate_modules(*declarations.groups(domain))
    scope = cast(str, spec["scope"])
    closed = inspect_model(
        validation,
        HostReadAuthority(resources=(), links=()),
        fixture.host.policy,
        fixture.host.ticket,
        child=spec["child"],
        channel=spec["channel"],
    )
    check(
        not closed.definitions and not closed.interfaces and not closed.compositions,
        "metadata leaked without a grant",
    )
    members = member_keys(spec)
    declarations_to_grant = (
        (declarations.ENTRY, PROJECTION, ()),
        *((key, PROJECTION, ()) for key in members),
        (composition, (), members),
    )
    grants: list[HostMetadataGrant] = []
    for key, fields, visible_members in declarations_to_grant:
        actions = [METADATA_ACTION]
        actions.extend(FIELD_ACTION_PREFIX + name for name in fields)
        actions.extend(
            MEMBER_ACTION_PREFIX + f"{item.identity}@{item.version}" for item in visible_members
        )
        for action in actions:
            grant_lab_permission(
                fixture, spec, entry.roles, METADATA_OPERATION, key.identity, action
            )
        grants.append(HostMetadataGrant(key, (scope,), fields, visible_members))
    opened = inspect_model(
        validation,
        HostReadAuthority(resources=(), links=(), metadata=tuple(grants)),
        fixture.host.policy,
        fixture.host.ticket,
        child=spec["child"],
        channel=spec["channel"],
    )
    interface_view = next(item for item in opened.interfaces if item.key == declarations.ENTRY)
    composition_view = next(item for item in opened.compositions if item.key == composition)
    check(
        {item.name for item in interface_view.fields} == set(PROJECTION),
        "metadata projection differs from the exact contract",
    )
    check(
        frozenset(composition_view.members) == frozenset(members),
        "metadata membership differs from the pinned set",
    )
    check(composition_view.fingerprint is None, "a caller view exposed a fingerprint")
    hidden = declarations.SHAPE_TWINS[domain]
    visible_definitions = {item.key for item in opened.definitions}
    check(hidden not in visible_definitions, "hidden metadata was disclosed")
    refusals = {
        "missing_pin": missing.to_dict(),
        "wrong_root": wrong_root.to_dict(),
        "digest_drift": drift.to_dict(),
    }
    expected = {
        "closure_digest": digest,
        "order_independent": True,
        "metadata_without_grant": "empty",
        "metadata_with_grant": (list(PROJECTION), tuple(key.identity for key in members)),
        "hidden_shape_twin": "absent",
    }
    observed = {
        "closure_digest": digest,
        "resolved_members": tuple(item.identity for item in resolved.manifest.members),
        "order_independent": reversed_digest == digest,
        "metadata_without_grant": "empty",
        "metadata_with_grant": (tuple(item.identity for item in composition_view.members),),
        "hidden_shape_twin": "absent" if hidden not in visible_definitions else "visible",
        "refusals": refusals,
        "provider_calls": fixture.provider_calls,
    }
    return expected, observed, "closure digest, exact metadata and three refusal vectors observed"


def global_inbox(entry: Entry) -> tuple[object, object, str]:
    """Check global order, count, canaries and preflight refusals."""
    fixture, spec = entry.fixture, entry.spec
    document = entry.document
    expected_first = oracle_page(spec, PENDING, 2)
    expected_tie = oracle_page(spec, "APPROVED", 20)
    first_keys_expected = cast(tuple[str, ...], expected_first["all_keys"])
    first_page_expected = cast(tuple[str, ...], expected_first["keys"])
    count_expected = cast(int, expected_first["count"])
    first_defs_expected = cast(tuple[tuple[str, str], ...], expected_first["all_definitions"])
    tie_keys_expected = cast(tuple[str, ...], expected_tie["all_keys"])
    tie_page_expected = cast(tuple[str, ...], expected_tie["keys"])
    tie_defs_expected = cast(tuple[tuple[str, str], ...], expected_tie["all_definitions"])
    first = fixture.read(queue_request())
    first_keys = tuple(row.key for row in first.rows)
    check(first_keys == first_page_expected, "first page differs from the independent oracle")
    check(first.count == count_expected, "filtered count differs from the independent oracle")
    check(
        all(typed_values(row.values) for row in first.rows),
        "a projected row has the wrong logical type",
    )
    second = fixture.read(queue_request(first.next_cursor))
    check(
        tuple(row.key for row in second.rows) == first_keys_expected[2:4],
        "continuation page differs from the oracle",
    )
    check(second.count == count_expected, "count changed between pages with unchanged data")
    tie = fixture.read(queue_request(status="APPROVED", limit=20))
    check(
        tuple(row.key for row in tie.rows) == tie_page_expected,
        "same-instant ties do not use exact type/key order",
    )
    seed = oracle_seed(spec)
    canaries = cast(tuple[tuple[str, str], ...], seed["cross_type_canaries"])
    shape_rows = cast(tuple[str, ...], seed["shape_rows"])
    observed_rows = (*first.rows, *second.rows, *tie.rows)
    observed_pairs = {
        (row.key, row.definition.identity, row.definition.version) for row in observed_rows
    }
    expected_pairs = {
        (key, definition[0], definition[1])
        for keys, definitions in (
            (first_keys_expected, first_defs_expected),
            (tie_keys_expected, tie_defs_expected),
        )
        for key, definition in zip(keys, definitions, strict=True)
    }
    check(observed_pairs <= expected_pairs, "a row came from an undeclared member or canary")
    check(
        not {(key, identity) for key, identity, _ in observed_pairs}.intersection(canaries),
        "a cross-type canary entered the set",
    )
    seen = {row.key for row in observed_rows}
    check(not seen.intersection(shape_rows), "a shape twin entered the set")
    forbidden = tokens(spec, fixture.layout)
    denied: dict[str, object] = {}
    vectors = (
        ("query", "read", "member_read"),
        ("projection", "status", "field_projection"),
        ("predicate", "status", "predicate_field"),
        ("order", "submitted_at", "order_field"),
        ("count", "count", "count_only"),
    )
    members = cast(list[Mapping[str, object]], spec["members"])
    for operation, action, label in vectors:
        target = cast(str, members[0]["identity"])
        before = trace(fixture)
        signature = entry.state.signature
        revoke_lab_permission(fixture, spec, entry.roles, operation, target, action)
        refusal = capture_refusal(lambda: fixture.read(queue_request()), forbidden)
        check(refusal.code == ErrorCode.DENIED.value, "a denial did not use the coarse DENIED code")
        check(refusal.phase == ErrorPhase.PREFLIGHT.value, "a denial did not stop at preflight")
        check(trace(fixture) == before, "a denied read reached a provider or handler")
        check(
            snapshot_state(fixture.database, document, fixture.spec.name, fixture.layout).signature
            == signature,
            "a denial mutated durable state",
        )
        grant_lab_permission(fixture, spec, entry.roles, operation, target, action)
        denied[label] = refusal.to_dict()
    hidden_target = cast(str, members[1]["identity"])
    before = trace(fixture)
    revoke_lab_permission(fixture, spec, entry.roles, "query", hidden_target, "read")
    hidden = capture_refusal(lambda: fixture.read(queue_request()), forbidden)
    check(trace(fixture) == before, "a hidden member caused a business fetch")
    check(
        hidden.phase == ErrorPhase.PREFLIGHT.value, "a hidden member was not refused at preflight"
    )
    grant_lab_permission(fixture, spec, entry.roles, "query", hidden_target, "read")
    before = trace(fixture)
    failure = capture_refusal(
        lambda: fixture.query_for(provider=FailingProvider(fixture)).query(queue_request()),
        forbidden,
    )
    check(
        failure.code == ErrorCode.UNAVAILABLE.value, "provider failure used the wrong coarse code"
    )
    check(failure.phase == ErrorPhase.READ.value, "provider failure was not reported in read phase")
    check(
        trace(fixture)["handler_sessions"] == before["handler_sessions"],
        "a failed fetch produced a handler page",
    )

    check(
        snapshot_state(fixture.database, document, fixture.spec.name, fixture.layout).signature
        == entry.state.signature,
        "a failed fetch mutated durable state",
    )
    expected = {
        "first_page": expected_first["keys"],
        "count": expected_first["count"],
        "tie_page": expected_tie["keys"],
        "denied_vectors": len(vectors) + 1,
    }
    observed = {
        "first_page": first_keys,
        "count": first.count,
        "tie_page": tuple(row.key for row in tie.rows),
        "denied_vectors": denied | {"hidden_member": hidden.to_dict()},
        "provider_failure": failure.to_dict(),
        "provider_calls_after_denials": before["provider_calls"],
    }
    return (
        expected,
        observed,
        "global page/count/tie, five preflight denials and read failure observed",
    )


__all__ = ["author_snapshot", "global_inbox", "pin_inspect_evolution"]
