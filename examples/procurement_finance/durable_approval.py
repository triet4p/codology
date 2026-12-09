"""Durable ``Budget`` locator dispatch for the approval-bearing graph.

The consumer carries only the opaque locator. The host resolves it under
fresh authority against the financing record pinned at issuance, reads the
purchase order and its independently revisioned limit fresh through the
read toolset, and derives ``amount_minor`` from the order's own settlement
amount — never from a caller-supplied number. The order handle, the limit
ref and the resolved budget ref then enter the one shared host invoke gate,
which re-decides invoke, read, delegation and field-write authority live,
at registration and again before commit, and seals an exact retained
closure when the approval condition waits.

The operation pin binds the exact approval action revision and the
declarations it reads or writes, limit included. The verifier compares the
pin against the loaded declarations before dispatch; a missing or
mismatched pin refuses before any business row is touched.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import uuid
from collections.abc import Mapping
from typing import cast

from codology.adapters.sqlite.storage import StorageBoundProvider
from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.policy import HostPolicyAuthority, PermissionClaim
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.business import QUERY_TOOL_NAME, HostReadToolset, ReadResource
from codology.host.invoke import MAX_AMOUNT_MINOR, HostInvokeToolset
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.host.read.durable_issuer import (
    DurableLocatorIssueRefused,
    HostDurableLocatorIssuer,
)
from codology.host.read.durable_resolver import DurableResolveRefused, HostDurableLocatorResolver
from codology.host.read.operation_pin import VerifiedOperationPin
from codology.host.rpc import HostToolCall, ToolReply
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey
from codology.read.query import OrderBy, SecureQueryProvider, query
from examples.atomic_approval import wiring
from examples.procurement_finance import approval_runtime, runtime

BUDGET_READ = wiring.READ_BUDGET
BUDGET_KEY = wiring.BUDGET_KEY
ORDER_KEY = wiring.ORDER_KEY
LIMIT_KEY = wiring.LIMIT_KEY
APPROVE_KEY = approval_runtime.APPROVE_KEY
RESERVE_KEY = wiring.RESERVE_KEY

#: The logical ``Budget`` fields the durable read may expose.
BUDGET_PROJECTION = ("ceiling", "reserved")
#: The order fields the host reads fresh to derive the approval amount.
ORDER_PROJECTION = ("status", "approved_amount", "settlement_amount")
#: The only limit field the host needs before dispatch: which budget it serves.
LIMIT_PROJECTION = ("budget_key",)

_REFUSED = ToolReply(("invoke refused",), is_error=True)
_MAX_REQUEST_KEY_LENGTH = 128
_MAX_TEXT_LENGTH = 256


def _source_digest(declaration: type[object]) -> str:
    source = inspect.getsource(declaration).encode("utf-8")
    return "sha256:" + hashlib.sha256(source).hexdigest()


def budget_read_authority() -> HostReadAuthority:
    """The exact host read configuration shared by issuance and resolution."""
    return HostReadAuthority(
        (
            HostReadResource(
                BUDGET_KEY,
                BUDGET_READ,
                (wiring.SCOPE,),
                frozenset({"projection", "order", "cursor", "predicate"}),
                {
                    "projection": BUDGET_PROJECTION,
                    "order": ("ceiling",),
                },
            ),
        ),
        (),
    )


def pin_dependencies(linked: LinkedDeclarations) -> tuple[tuple[DefinitionKey, str], ...]:
    """The exact declarations an operation pin for this graph must digest."""
    expected: list[tuple[DefinitionKey, str]] = []
    for key in (ORDER_KEY, BUDGET_KEY, LIMIT_KEY, RESERVE_KEY):
        loaded = linked.definitions.get(key.identity)
        if loaded is None or loaded.definition.version != key.version:
            raise ValueError("the linked graph does not contain a pinned dependency.")
        expected.append((key, _source_digest(loaded.definition.declaration)))
    return tuple(expected)


def _text(value: object, maximum: int) -> str:
    if not isinstance(value, str) or not value or len(value) > maximum:
        raise ValueError("a bounded text argument is required.")
    return value


def _amount(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= MAX_AMOUNT_MINOR:
        raise ValueError("the order settlement amount is outside the accepted range.")
    return value


class BudgetLocatorIssuer:
    """Issue locators only for the host-selected Budget row under live reads."""

    def __init__(
        self,
        provider: SecureQueryProvider,
        policy: HostPolicyAuthority,
        ticket: HostSession,
        key_registry: HostKeyRegistry,
        issuer: HostDurableLocatorIssuer,
        *,
        child: str,
        channel: str,
        budget_key: str = "B-1",
    ) -> None:
        self._provider = provider
        self._policy = policy
        self._ticket = ticket
        self._keys = key_registry
        self._issuer = issuer
        self._child = child
        self._channel = channel
        self._budget_key = budget_key
        self._authority = budget_read_authority()
        self._boundary = PrincipalBoundary(policy)
        self._origin = issuer.bind_origin()

    def issue(self, operation_ref: str) -> str:
        """Read the exact Budget under current authority, then persist it."""
        try:
            snapshot = self._authority.snapshot(
                self._policy,
                self._ticket,
                child=self._child,
                channel=self._channel,
                declared={},
                boundary=self._boundary,
            )
            grant = snapshot.read_grant(BUDGET_KEY)
            query_policy = snapshot.query_policy(BUDGET_KEY)
            principal = snapshot.principal((BUDGET_KEY,))
            if grant is None or query_policy is None or principal is None:
                raise DurableLocatorIssueRefused()
            if not self._keys.permits(BUDGET_KEY, grant.tenant, self._budget_key):
                raise DurableLocatorIssueRefused()
            page = query(
                provider=self._provider,
                principal=principal,
                grant=grant,
                from_=BUDGET_KEY,
                target=runtime.Budget,
                order=OrderBy("ceiling"),
                limit=1,
                count_requested=False,
                policy=query_policy,
            )
            if len(page.rows) != 1:
                raise DurableLocatorIssueRefused()
            row = page.rows[0]
            if row.key != self._budget_key or self._keys.is_retired(
                BUDGET_KEY, grant.tenant, row.key
            ):
                raise DurableLocatorIssueRefused()
            return self._issuer.issue(
                row,
                snapshot,
                origin=self._origin,
                operation_ref=operation_ref,
            )
        except DurableLocatorIssueRefused:
            raise
        except Exception:
            raise DurableLocatorIssueRefused() from None


def order_read_resource() -> ReadResource:
    """The fresh order read the host derives the amount from."""
    return ReadResource(
        ORDER_KEY,
        runtime.PurchaseOrder,
        (PermissionClaim(ORDER_KEY.identity, "read", wiring.READ_ORDER),),
        (wiring.SCOPE,),
        ORDER_PROJECTION,
        OrderBy("id"),
    )


def limit_read_resource() -> ReadResource:
    """The fresh limit read naming the budget its ceiling serves."""
    return ReadResource(
        LIMIT_KEY,
        runtime.BudgetLimit,
        (PermissionClaim(LIMIT_KEY.identity, "read", wiring.READ_LIMIT),),
        (wiring.SCOPE,),
        LIMIT_PROJECTION,
        OrderBy("id"),
    )


class DurableBudgetApprover:
    """Host-internal entry consuming a durable Budget locator.

    A caller supplies only the opaque locator, the order key, a reason and a
    request key. The host resolves the budget, reads the order and the limit
    fresh, derives the amount from the order row and invokes the shared
    host gate; no amount and no picked limit ref ever enter from the caller.
    """

    def __init__(
        self,
        invoke: HostInvokeToolset,
        resolver: HostDurableLocatorResolver,
        read: HostReadToolset,
        provider: object,
        policy: HostPolicyAuthority,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
        linked: LinkedDeclarations,
    ) -> None:
        contract = invoke.contract
        if (
            contract.action != APPROVE_KEY
            or contract.order != ORDER_KEY
            or contract.budget != BUDGET_KEY
            or contract.limit != LIMIT_KEY
            or not child
            or not channel
        ):
            raise ValueError("the invoke contract must pin the approval graph exactly.")
        self._invoke = invoke
        self._resolver = resolver
        self._read = read
        self._provider = provider
        self._policy = policy
        self._ticket = ticket
        self._child = child
        self._channel = channel
        self._linked = linked
        self._boundary = PrincipalBoundary(policy)
        self._dependencies = pin_dependencies(linked)

    def invoke(
        self,
        locator: object,
        order_key: object,
        *,
        reason: object,
        request_key: object,
        grants: object,
    ) -> ToolReply:
        """Invoke the pinned Action, deriving its amount from the fresh order."""
        try:
            return self._invoke_durable(
                locator,
                order_key,
                reason=reason,
                request_key=request_key,
                grants=grants,
            )
        except Exception:
            return _REFUSED

    def _invoke_durable(
        self,
        locator: object,
        order_key: object,
        *,
        reason: object,
        request_key: object,
        grants: object,
    ) -> ToolReply:
        if not isinstance(grants, SessionGrantSet):
            raise ValueError("a session grant set is required.")
        text = _text(reason, _MAX_TEXT_LENGTH)
        key = _text(request_key, _MAX_REQUEST_KEY_LENGTH)
        order = _text(order_key, _MAX_TEXT_LENGTH)
        wiring.validate_budget_limit_binding(cast(StorageBoundProvider, self._provider))
        snapshot = self._resolver.authority.snapshot(
            self._policy,
            self._ticket,
            child=self._child,
            channel=self._channel,
            declared={},
            boundary=self._boundary,
        )
        resolved = self._resolver.resolve(
            locator,  # type: ignore[arg-type]
            snapshot=snapshot,
            expected_definition=BUDGET_KEY,
            revision="exact",
            verify_operation=self._verify_pin,
        )
        if resolved.definition != BUDGET_KEY:
            raise DurableResolveRefused("definition")
        order_handle, amount_minor = self._fresh_order(order, grants)
        limit_ref = self._fresh_limit(resolved.ref.key, grants)
        return self._invoke.invoke_durable(
            order_handle,
            resolved.ref,
            reason=text,
            request_key=key,
            grants=grants,
            amount_minor=amount_minor,
            limit_ref=limit_ref,
        )

    def _rows(
        self, definition: DefinitionKey, grants: SessionGrantSet
    ) -> list[Mapping[str, object]]:
        reply = self._read.dispatch(
            HostToolCall(
                f"call-{uuid.uuid4().hex}",
                f"toolu-{uuid.uuid4().hex}",
                QUERY_TOOL_NAME,
                {"definition": definition.identity, "limit": 10, "count": True},
            ),
            grants,
        )
        if reply.is_error or not reply.texts:
            raise ValueError("the fresh read was refused.")
        parsed: object = json.loads(reply.texts[0])
        if not isinstance(parsed, dict):
            raise ValueError("the fresh read reply is malformed.")
        document = cast(dict[str, object], parsed)
        rows = document.get("rows")
        if not isinstance(rows, list):
            raise ValueError("the fresh read reply is malformed.")
        return [cast(Mapping[str, object], row) for row in cast(list[object], rows)]

    def _fresh_order(self, order_key: str, grants: SessionGrantSet) -> tuple[str, int]:
        matches = [row for row in self._rows(ORDER_KEY, grants) if row.get("key") == order_key]
        if len(matches) != 1:
            raise ValueError("the fresh order is absent or ambiguous.")
        fields_obj = matches[0].get("fields")
        handle = matches[0].get("handle")
        if not isinstance(fields_obj, Mapping) or not isinstance(handle, str) or not handle:
            raise ValueError("the fresh order row is incomplete.")
        fields = cast(Mapping[str, object], fields_obj)
        if fields.get("status") != "PENDING_APPROVAL":
            raise ValueError("the fresh order is not pending approval.")
        return handle, _amount(fields.get("settlement_amount"))

    def _fresh_limit(self, budget_key: str, grants: SessionGrantSet) -> object:
        matches: list[Mapping[str, object]] = []
        for row in self._rows(LIMIT_KEY, grants):
            fields_obj = row.get("fields")
            if (
                isinstance(fields_obj, Mapping)
                and cast(Mapping[str, object], fields_obj).get("budget_key") == budget_key
            ):
                matches.append(row)
        if len(matches) != 1:
            raise ValueError("the fresh limit is absent or ambiguous.")
        handle = matches[0].get("handle")
        if not isinstance(handle, str) or not handle:
            raise ValueError("the fresh limit row is incomplete.")
        return self._read.ref_for(handle, LIMIT_KEY, grants)

    def _verify_pin(self, pin: VerifiedOperationPin) -> None:
        operation = pin.operation
        if (
            operation.kind != "Action"
            or (operation.identity, operation.version)
            != (APPROVE_KEY.identity, APPROVE_KEY.version)
            or self._invoke.contract.bound.action != APPROVE_KEY
        ):
            raise DurableResolveRefused("binding")
        loaded = self._linked.definitions.get(APPROVE_KEY.identity)
        if (
            loaded is None
            or loaded.definition.version != APPROVE_KEY.version
            or _source_digest(loaded.definition.declaration) != pin.artifact_digest
        ):
            raise DurableResolveRefused("binding")
        pinned = {(item.identity, item.version, item.digest) for item in pin.dependencies}
        expected = {(key.identity, key.version, digest) for key, digest in self._dependencies}
        if pinned != expected:
            raise DurableResolveRefused("binding")


__all__ = [
    "APPROVE_KEY",
    "BUDGET_KEY",
    "BUDGET_PROJECTION",
    "BUDGET_READ",
    "LIMIT_KEY",
    "LIMIT_PROJECTION",
    "ORDER_KEY",
    "ORDER_PROJECTION",
    "RESERVE_KEY",
    "BudgetLocatorIssuer",
    "DurableBudgetApprover",
    "budget_read_authority",
    "limit_read_resource",
    "order_read_resource",
    "pin_dependencies",
]
