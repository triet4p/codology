"""Exact dispatch from a durable Budget into the pinned approval Action.

These checks exercise the dispatch gate: the host-internal adapter validates
amount input, resolves one exact Budget, checks the trusted operation and
execution binding before dispatch, and never uses a Budget handle. Pending
lifecycle and installed-process evidence belong to later lanes.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from host_durable_approval_support import (
    PIN_REFERENCE,
    REQUEST_KEY,
    RESOLVER_CREDENTIAL,
    DispatchLab,
    _swapped_pin,
    _tampered_pin,
    body,
    build_lab,
    invoke_dispatch,
    issue_locator,
    ledger_rows,
    observe,
    open_host,
    order_handle,
    refused,
    verify_binding,
)

from codology.host.read.operation_pin import VerifiedOperationPin


@pytest.fixture()
def lab(tmp_path: Path) -> Iterator[DispatchLab]:
    root = tmp_path / "dispatch-lab"
    try:
        yield build_lab(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_dispatch_creates_one_pending_execution_with_a_real_sealer(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    try:
        before = observe(lab.database)
        locator = issue_locator(host, "issue-dispatch-positive")
        handle = order_handle(host)
        reply = invoke_dispatch(host, locator, handle)

        pending = body(reply)
        execution_id = pending["execution_id"]
        assert pending["status"] == "AWAITING_APPROVAL"
        assert pending["request_key"] == REQUEST_KEY
        assert isinstance(execution_id, str) and execution_id
        assert locator not in execution_id
        after = observe(lab.database)

        assert after["orders"] == before["orders"]
        assert after["budgets"] == before["budgets"]
        assert after["decisions"] == before["decisions"] == ()
        assert after["audit"] == before["audit"] == ()
        ledger = ledger_rows(lab.database)
        assert len(ledger) == 1
        assert ledger[0][:2] == ("tenant-a", "procurement-requester")
        assert ledger[0][3] == REQUEST_KEY
        assert "AWAITING" in str(ledger[0][4])
        assert any(lab.closure_root.iterdir())
    finally:
        host.workflow.close()


def test_dispatch_stale_budget_revision_refuses_without_a_record(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    try:
        locator = issue_locator(host, "issue-dispatch-stale")
        handle = order_handle(host)
        with sqlite3.connect(lab.database) as connection:
            connection.execute(
                "UPDATE budgets SET version = version + 1 WHERE tenant = 'tenant-a' AND id = 'B-1'"
            )
        before = observe(lab.database)
        refused(invoke_dispatch(host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()


def test_dispatch_wrong_audience_refuses_before_a_business_read(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    other = open_host(
        lab, wrong_audience=True, trust_suffix="audience", external_verify=verify_binding(lab)
    )
    try:
        locator = issue_locator(host, "issue-dispatch-audience")
        handle = order_handle(host)
        before = observe(lab.database)
        refused(invoke_dispatch(other, locator, handle), locator, RESOLVER_CREDENTIAL)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()
        other.workflow.close()


def test_dispatch_wrong_tenant_refuses_before_a_business_read(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    other = open_host(
        lab,
        tenant="tenant-b",
        subject="tenant-b-requester",
        trust_suffix="other",
        external_verify=verify_binding(lab),
    )
    try:
        locator = issue_locator(host, "issue-dispatch-tenant")
        handle = order_handle(host)
        before = observe(lab.database)
        refused(invoke_dispatch(other, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()
        other.workflow.close()


def test_dispatch_revoked_invoke_authority_refuses_before_pending(lab: DispatchLab) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    try:
        locator = issue_locator(host, "issue-dispatch-revoked")
        handle = order_handle(host)
        host.authority.revoke_permission(
            "procurement-requester",
            "tenant-a",
            "invoke",
            "procurement.approve_purchase_order",
            "approve",
            "team-1",
            actor="operator",
        )
        before = observe(lab.database)
        refused(invoke_dispatch(host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()


def test_dispatch_tampered_binding_pin_refuses_before_a_business_read(lab: DispatchLab) -> None:
    issuer_host = open_host(lab, trust_suffix="issuer")
    bad_host = open_host(
        lab,
        pin=_tampered_pin(lab),
        trust_suffix="dispatch",
        external_verify=verify_binding(lab),
    )
    try:
        locator = issue_locator(issuer_host, "issue-dispatch-badpin")
        handle = order_handle(issuer_host)
        before = observe(lab.database)
        refused(invoke_dispatch(bad_host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        issuer_host.workflow.close()
        bad_host.workflow.close()


@pytest.mark.parametrize("amount", (None, True, 0, -1, 1_000_000_001))
def test_dispatch_invalid_amount_is_refused_before_resolution(
    lab: DispatchLab, amount: object
) -> None:
    host = open_host(lab, external_verify=verify_binding(lab))
    try:
        locator = issue_locator(host, f"issue-dispatch-amount-{amount}")
        handle = order_handle(host)
        before = observe(lab.database)
        refused(invoke_dispatch(host, locator, handle, amount=amount), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()


def test_dispatch_missing_operation_pin_refuses_without_a_record(lab: DispatchLab) -> None:
    issuer_host = open_host(lab, trust_suffix="issuer")
    no_pin = open_host(
        lab, omit_pin=True, trust_suffix="no-pin", external_verify=verify_binding(lab)
    )
    try:
        locator = issue_locator(issuer_host, "issue-dispatch-nopin")
        handle = order_handle(issuer_host)
        before = observe(lab.database)
        refused(invoke_dispatch(no_pin, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        issuer_host.workflow.close()
        no_pin.workflow.close()


def test_dispatch_without_a_binding_verifier_refuses_before_pending(lab: DispatchLab) -> None:
    host = open_host(lab)
    try:
        locator = issue_locator(host, "issue-dispatch-no-verifier")
        handle = order_handle(host)
        before = observe(lab.database)
        refused(invoke_dispatch(host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        host.workflow.close()


def test_dispatch_swapped_self_consistent_pin_refuses_before_pending(lab: DispatchLab) -> None:
    issuer_host = open_host(lab, trust_suffix="issuer")
    swapped_host = open_host(
        lab,
        pin=_swapped_pin(lab),
        trust_suffix="swapped",
        external_verify=verify_binding(lab),
    )
    try:
        locator = issue_locator(issuer_host, "issue-dispatch-swapped")
        handle = order_handle(issuer_host)
        before = observe(lab.database)
        refused(invoke_dispatch(swapped_host, locator, handle), locator, PIN_REFERENCE)
        assert observe(lab.database) == before
        assert ledger_rows(lab.database) == ()
    finally:
        issuer_host.workflow.close()
        swapped_host.workflow.close()


def test_external_binding_gate_refuses_swapped_live_pin(lab: DispatchLab) -> None:
    check = verify_binding(lab)
    trusted = lab.trusted_pin
    check(
        VerifiedOperationPin(
            operation=trusted.operation,
            manifest_digest=trusted.manifest_digest,
            artifact_digest=trusted.artifact_digest,
            dependencies=trusted.dependencies,
        )
    )
    swapped = _swapped_pin(lab)
    with pytest.raises(ValueError):
        check(
            VerifiedOperationPin(
                operation=swapped.operation,
                manifest_digest=swapped.manifest_digest,
                artifact_digest=swapped.artifact_digest,
                dependencies=swapped.dependencies,
            )
        )
