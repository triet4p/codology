"""Whole-set admission and the portable read port.

Each case provisions the real authority store and one live host session, then
exercises the admission gate before any provider fetch. Refusals assert one
coarse preflight code/phase and a zero business-fetch count; the spy provider
raises if it is ever reached.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import cast

import pytest
from set_read_support import (
    ALL_CAPABILITIES,
    CONTRACT_KEY,
    EXPENSE_KEY,
    INBOX_KEY,
    INSTANT_COMPARATOR,
    OTHER_SCOPE,
    PIN_REFERENCE,
    PURCHASE_KEY,
    SCOPE,
    SUBJECT,
    TENANT,
    TEXT_COMPARATOR,
    Catalog,
    Clock,
    Fixture,
    SpyProvider,
    build_fixture,
    default_fields,
    default_request,
    make_binding,
    open_other_tenant,
    open_stranger,
    read_resources,
    revoke,
)

from codology.errors import CodologyError, ErrorCode, ErrorPhase
from codology.host.read.authority import HostReadAuthority
from codology.host.read.set_read_gate import (
    SetReadHost,
    admit_pinned_set_read,
    admit_set_read,
    read_set,
)
from codology.model.read_manifest import read_manifest_digest
from codology.model.snapshot import DefinitionKey
from codology.read.query import AllOf, Comparison, QueryPage
from codology.read.set_read_contract import (
    SetBounds,
    SetFieldBinding,
    SetMemberBinding,
    SetReadCapability,
    SetReadDeployment,
    SetReadRequest,
)


def _members() -> tuple[DefinitionKey, ...]:
    return tuple(sorted((PURCHASE_KEY, EXPENSE_KEY), key=lambda key: (key.identity, key.version)))


def _refused(
    fixture: Fixture,
    *,
    host: SetReadHost | None = None,
    deployment: SetReadDeployment | None = None,
    request: SetReadRequest | None = None,
    declared: object = None,
    code: ErrorCode = ErrorCode.DENIED,
) -> CodologyError:
    provider = SpyProvider()
    with pytest.raises(CodologyError) as caught:
        read_set(
            provider=provider,
            host=fixture.host if host is None else host,
            closure=fixture.closure,
            deployment=fixture.deployment if deployment is None else deployment,
            request=default_request() if request is None else request,
            declared=cast(Mapping[str, object] | None, declared),
        )
    assert provider.calls == 0
    refused = caught.value
    assert refused.code is code
    assert refused.phase is ErrorPhase.PREFLIGHT
    for hidden in ("purchase_order", "expense_request", "reviewable", "inbox"):
        assert hidden not in str(refused)
    return refused


def test_admission_authorizes_the_whole_set_with_one_live_decision(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    provider = SpyProvider()

    admitted = admit_set_read(
        host=fixture.host,
        closure=fixture.closure,
        deployment=fixture.deployment,
        request=default_request(),
    )

    assert provider.calls == 0
    assert admitted.contract == CONTRACT_KEY
    assert admitted.root == INBOX_KEY
    assert admitted.closure == read_manifest_digest(fixture.manifest)
    assert admitted.principal == SUBJECT
    assert admitted.tenant == TENANT
    assert tuple(member.definition for member in admitted.members) == _members()
    for member in admitted.members:
        assert member.tenant == TENANT
        assert member.scopes == (SCOPE,)
        assert member.mapping_revision
        assert member.bounds.max_limit == 50
        assert member.capabilities == ALL_CAPABILITIES

    provider = SpyProvider([QueryPage((), 0, None)])
    page = read_set(
        provider=provider,
        host=fixture.host,
        closure=fixture.closure,
        deployment=fixture.deployment,
        request=default_request(),
    )
    assert page.count == 0
    assert provider.calls == 1
    assert provider.requests[0].revision == admitted.revision


def test_one_member_denied_stops_the_whole_set_before_fetch(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    revoke(fixture.authority, "projection", EXPENSE_KEY.identity, "status")
    _refused(fixture)


@pytest.mark.parametrize("operation", ["projection", "predicate", "order", "count", "cursor"])
def test_each_operation_is_checked_for_every_member(tmp_path: Path, operation: str) -> None:
    fixture = build_fixture(tmp_path)
    action = {
        "projection": "status",
        "predicate": "predicate",
        "order": "submitted_at",
        "count": "count",
        "cursor": "cursor",
    }[operation]
    revoke(fixture.authority, operation, EXPENSE_KEY.identity, action)
    request = default_request()
    if operation == "count":
        request = default_request(count_requested=True)
    elif operation == "cursor":
        request = default_request(cursor="opaque-position")
    _refused(fixture, request=request)


def test_predicate_field_authority_is_separate_from_projection(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    revoke(fixture.authority, "predicate", PURCHASE_KEY.identity, "status")
    _refused(fixture)


@pytest.mark.parametrize(
    "case",
    ["missing", "revoked", "expired", "malformed", "unavailable", "principal", "tenant", "scope"],
)
def test_authority_failures_are_one_coarse_preflight_denial(tmp_path: Path, case: str) -> None:
    clock = Clock()
    fixture = build_fixture(tmp_path, clock=clock)
    host = fixture.host
    declared: object = None

    if case == "missing":
        host = fixture.host_for(
            config=HostReadAuthority(read_resources(omit=frozenset({EXPENSE_KEY})), ())
        )
    elif case == "revoked":
        revoke(fixture.authority, "query", PURCHASE_KEY.identity, "read")
    elif case == "expired":
        clock.now = 901.0
    elif case == "malformed":
        declared = {"tenant": TENANT}
    elif case == "unavailable":
        fixture.authority_path.write_bytes(b"")
    elif case == "principal":
        host = fixture.host_for(ticket=open_stranger(fixture))
    elif case == "tenant":
        host = fixture.host_for(ticket=open_other_tenant(fixture))
    else:
        host = fixture.host_for(
            config=HostReadAuthority(read_resources(scopes=(SCOPE, OTHER_SCOPE)), ())
        )

    _refused(fixture, host=host, declared=declared)


def test_invalid_declared_mapping_is_invalid_input(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    _refused(fixture, declared=object(), code=ErrorCode.INVALID_INPUT)


def test_request_shape_is_checked_before_authority(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    fixture.registry.close()
    _refused(
        fixture,
        request=default_request(projection=("status", "extra")),
        code=ErrorCode.UNSUPPORTED,
    )


def test_absent_member_binding_is_unsupported(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    deployment = SetReadDeployment(CONTRACT_KEY, (make_binding(PURCHASE_KEY),))
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_sealed_binding_detects_contract_drift(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    drifted = replace(make_binding(EXPENSE_KEY), contract=DefinitionKey("workflow.other", "1.0.0"))
    deployment = SetReadDeployment(CONTRACT_KEY, (make_binding(PURCHASE_KEY), drifted))
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_sealed_binding_detects_mapping_drift(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    sealed = make_binding(PURCHASE_KEY)
    fields = default_fields()
    fields["status"] = SetFieldBinding("moved_status", str, None, TEXT_COMPARATOR)
    drifted = replace(sealed, fields=fields)
    deployment = SetReadDeployment(CONTRACT_KEY, (drifted, make_binding(EXPENSE_KEY)))
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_mapping_type_drift_is_unsupported(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    fields = default_fields()
    fields["submitted_at"] = SetFieldBinding("submitted_at", str, "utc", INSTANT_COMPARATOR)
    deployment = SetReadDeployment(
        CONTRACT_KEY,
        (make_binding(PURCHASE_KEY, fields=fields), make_binding(EXPENSE_KEY)),
    )
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_missing_contract_field_binding_is_unsupported(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    fields = default_fields()
    del fields["submitted_at"]
    deployment = SetReadDeployment(
        CONTRACT_KEY,
        (make_binding(PURCHASE_KEY, fields=fields), make_binding(EXPENSE_KEY)),
    )
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_absent_order_comparator_is_unsupported(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    fields = default_fields()
    fields["submitted_at"] = SetFieldBinding("submitted_at", datetime, "utc", None)
    deployment = SetReadDeployment(
        CONTRACT_KEY,
        (make_binding(PURCHASE_KEY, fields=fields), make_binding(EXPENSE_KEY)),
    )
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_comparator_type_drift_is_unsupported(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    fields = default_fields()
    fields["submitted_at"] = SetFieldBinding("submitted_at", datetime, "utc", TEXT_COMPARATOR)
    deployment = SetReadDeployment(
        CONTRACT_KEY,
        (make_binding(PURCHASE_KEY, fields=fields), make_binding(EXPENSE_KEY)),
    )
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_absent_bounds_are_unsupported(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    deployment = SetReadDeployment(
        CONTRACT_KEY,
        (make_binding(PURCHASE_KEY, bounds=None), make_binding(EXPENSE_KEY)),
    )
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_request_beyond_member_bounds_is_unsupported(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    deployment = SetReadDeployment(
        CONTRACT_KEY,
        (make_binding(PURCHASE_KEY, bounds=SetBounds(1)), make_binding(EXPENSE_KEY)),
    )
    _refused(
        fixture,
        deployment=deployment,
        request=default_request(limit=2),
        code=ErrorCode.UNSUPPORTED,
    )


@pytest.mark.parametrize("definition", [PURCHASE_KEY, EXPENSE_KEY])
def test_absent_capability_is_unsupported(tmp_path: Path, definition: DefinitionKey) -> None:
    fixture = build_fixture(tmp_path)
    narrower = ALL_CAPABILITIES - {SetReadCapability.ORDER}
    deployment = SetReadDeployment(
        CONTRACT_KEY,
        tuple(
            make_binding(
                member, capabilities=narrower if member == definition else ALL_CAPABILITIES
            )
            for member in (PURCHASE_KEY, EXPENSE_KEY)
        ),
    )
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_sealed_binding_detects_capability_drift(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    drifted = replace(
        make_binding(PURCHASE_KEY),
        capabilities=ALL_CAPABILITIES - {SetReadCapability.ORDER},
    )
    deployment = SetReadDeployment(CONTRACT_KEY, (drifted, make_binding(EXPENSE_KEY)))
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_deployment_contract_drift_is_unsupported(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    deployment = replace(fixture.deployment, contract=DefinitionKey("workflow.other", "1.0.0"))
    _refused(fixture, deployment=deployment, code=ErrorCode.UNSUPPORTED)


def test_projection_outside_the_contract_is_unsupported(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    _refused(
        fixture,
        request=default_request(projection=("status", "extra")),
        code=ErrorCode.UNSUPPORTED,
    )


def test_predicate_operand_type_must_match_the_contract(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    predicate = AllOf((Comparison("submitted_at", "==", "not-an-instant"),))
    _refused(
        fixture,
        request=default_request(predicate=predicate),
        code=ErrorCode.INVALID_INPUT,
    )


def test_null_predicate_needs_a_nullable_contract_field(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    predicate = Comparison("status", "==", None)
    _refused(
        fixture,
        request=default_request(predicate=predicate),
        code=ErrorCode.INVALID_INPUT,
    )


def test_pinned_admission_resolves_the_trusted_catalog(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    admitted = admit_pinned_set_read(
        reference=PIN_REFERENCE,
        expected_root=INBOX_KEY,
        catalog=Catalog(fixture.manifest),
        deployments=fixture.linked,
        host=fixture.host,
        deployment=fixture.deployment,
        request=default_request(),
    )
    assert admitted.root == INBOX_KEY
    assert admitted.closure == read_manifest_digest(fixture.manifest)


def test_missing_or_wrong_pin_closes_at_preflight(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    for catalog, expected_root in (
        (Catalog(None), INBOX_KEY),
        (Catalog(fixture.manifest), PURCHASE_KEY),
    ):
        with pytest.raises(CodologyError) as caught:
            admit_pinned_set_read(
                reference=PIN_REFERENCE,
                expected_root=expected_root,
                catalog=catalog,
                deployments=fixture.linked,
                host=fixture.host,
                deployment=fixture.deployment,
                request=default_request(),
            )
        assert caught.value.code is ErrorCode.UNAVAILABLE
        assert caught.value.phase is ErrorPhase.PREFLIGHT


def test_admitted_revision_binds_request_and_member_binding(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    first = admit_set_read(
        host=fixture.host,
        closure=fixture.closure,
        deployment=fixture.deployment,
        request=default_request(),
    )
    wider = admit_set_read(
        host=fixture.host,
        closure=fixture.closure,
        deployment=fixture.deployment,
        request=default_request(limit=11),
    )
    reordered = admit_set_read(
        host=fixture.host,
        closure=fixture.closure,
        deployment=fixture.deployment,
        request=default_request(projection=("submitted_at", "status")),
    )
    rebound = admit_set_read(
        host=fixture.host,
        closure=fixture.closure,
        deployment=SetReadDeployment(
            CONTRACT_KEY,
            (
                make_binding(PURCHASE_KEY, bounds=SetBounds(40)),
                make_binding(EXPENSE_KEY),
            ),
        ),
        request=default_request(),
    )
    assert len({first.revision, wider.revision, reordered.revision, rebound.revision}) == 4


def test_continuation_scope_is_independent_of_cursor_position(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    first = admit_set_read(
        host=fixture.host,
        closure=fixture.closure,
        deployment=fixture.deployment,
        request=default_request(),
    )
    continuation = admit_set_read(
        host=fixture.host,
        closure=fixture.closure,
        deployment=fixture.deployment,
        request=default_request(cursor="opaque-position"),
    )
    assert first.revision == continuation.revision


def test_admitted_member_carries_scope_but_no_raw_grant(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    admitted = admit_set_read(
        host=fixture.host,
        closure=fixture.closure,
        deployment=fixture.deployment,
        request=default_request(),
    )
    for member in admitted.members:
        assert not hasattr(member, "grant")
        assert not hasattr(member, "policy")
        assert member.scopes == (SCOPE,)
    assert not hasattr(admitted, "grants")


def test_deployment_refuses_duplicate_member_bindings() -> None:
    with pytest.raises(ValueError):
        SetReadDeployment(
            CONTRACT_KEY,
            (make_binding(PURCHASE_KEY), make_binding(PURCHASE_KEY)),
        )


def test_request_constructor_refuses_malformed_shape() -> None:
    with pytest.raises(TypeError):
        SetReadRequest(cast(tuple[str, ...], "status"), order=default_request().order)
    with pytest.raises(ValueError):
        SetReadRequest((), order=default_request().order)
    with pytest.raises(ValueError):
        SetReadRequest(("status", "status"), order=default_request().order)
    with pytest.raises(ValueError):
        SetReadRequest(("status",), order=default_request().order, limit=0)


def test_member_binding_refuses_malformed_field_values() -> None:
    with pytest.raises(TypeError):
        SetMemberBinding(
            PURCHASE_KEY,
            CONTRACT_KEY,
            {"status": cast(SetFieldBinding, "not-a-binding")},
            None,
            frozenset(),
            "",
        )
