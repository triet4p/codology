"""Host-internal durable issuance and invocation for the Action's Budget input.

This lab seam reuses the existing typed query, live read authority, lifecycle
registry, durable issuer and durable resolver. It is deliberately not an RPC
or a tool surface.
"""

from __future__ import annotations

import hashlib
import inspect

from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.host.invoke import HostInvokeToolset
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.host.read.durable_issuer import (
    DurableLocatorIssueRefused,
    HostDurableLocatorIssuer,
)
from codology.host.read.durable_resolver import (
    DurableResolveRefused,
    HostDurableLocatorResolver,
)
from codology.host.read.operation_pin import VerifiedOperationPin
from codology.host.rpc import ToolReply
from codology.read.query import OrderBy, SecureQueryProvider, query
from examples.conditional_approval import declarations as d
from examples.conditional_approval import wiring

BUDGET_READ = "budget.read"
_BUDGET_KEY = "B-1"
_BUDGET_PROJECTION = ("ceiling", "reserved")
_REFUSED = ToolReply(("invoke refused",), is_error=True)


def budget_read_authority() -> HostReadAuthority:
    """The exact host read configuration shared by issuance and resolution."""
    return HostReadAuthority(
        (
            HostReadResource(
                wiring.BUDGET_KEY,
                BUDGET_READ,
                (wiring.SCOPE,),
                frozenset({"projection", "order", "cursor", "predicate"}),
                {
                    "projection": _BUDGET_PROJECTION,
                    "order": ("ceiling",),
                },
            ),
        ),
        (),
    )


class ActionBudgetLocatorIssuer:
    """Issue locators only for the host-selected Action's exact Budget row."""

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
    ) -> None:
        self._provider = provider
        self._policy = policy
        self._ticket = ticket
        self._keys = key_registry
        self._issuer = issuer
        self._child = child
        self._channel = channel
        self._authority = budget_read_authority()
        self._boundary = PrincipalBoundary(policy)
        self._origin = issuer.bind_origin()

    def issue(self, operation_ref: str) -> str:
        """Read the exact Action Budget under current authority, then persist it."""
        try:
            snapshot = self._authority.snapshot(
                self._policy,
                self._ticket,
                child=self._child,
                channel=self._channel,
                declared={},
                boundary=self._boundary,
            )
            grant = snapshot.read_grant(wiring.BUDGET_KEY)
            query_policy = snapshot.query_policy(wiring.BUDGET_KEY)
            principal = snapshot.principal((wiring.BUDGET_KEY,))
            if grant is None or query_policy is None or principal is None:
                raise DurableLocatorIssueRefused()
            if not self._keys.permits(wiring.BUDGET_KEY, grant.tenant, _BUDGET_KEY):
                raise DurableLocatorIssueRefused()
            page = query(
                provider=self._provider,
                principal=principal,
                grant=grant,
                from_=wiring.BUDGET_KEY,
                target=d.Budget,
                order=OrderBy("ceiling"),
                limit=1,
                count_requested=False,
                policy=query_policy,
            )
            if len(page.rows) != 1:
                raise DurableLocatorIssueRefused()
            row = page.rows[0]
            if row.key != _BUDGET_KEY or self._keys.is_retired(
                wiring.BUDGET_KEY, grant.tenant, row.key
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


def _source_digest(declaration: type[object]) -> str:
    source = inspect.getsource(declaration).encode("utf-8")
    return "sha256:" + hashlib.sha256(source).hexdigest()


class ActionBudgetDurableInvoker:
    """Host-internal Action entry consuming a durable Budget locator.

    The host wires the resolver, the execution-bound invoke toolset and the
    live session. A caller supplies only the opaque locator, the order handle
    obtained from an authorized read and business input; no new child tool is
    registered.
    """

    def __init__(
        self,
        invoke: HostInvokeToolset,
        resolver: HostDurableLocatorResolver,
        policy: HostPolicyAuthority,
        ticket: HostSession,
        *,
        child: str,
        channel: str,
    ) -> None:
        if not child or not channel:
            raise ValueError("child and channel ids are required.")
        self._invoke = invoke
        self._resolver = resolver
        self._policy = policy
        self._ticket = ticket
        self._child = child
        self._channel = channel
        self._boundary = PrincipalBoundary(policy)

    def invoke(
        self,
        locator: str,
        order_handle: str,
        *,
        reason: str,
        request_key: str,
        grants: SessionGrantSet,
    ) -> ToolReply:
        """Invoke the pinned Action, resolving its Budget from the locator."""
        try:
            return self._invoke_durable(
                locator,
                order_handle,
                reason=reason,
                request_key=request_key,
                grants=grants,
            )
        except Exception:
            return _REFUSED

    def _invoke_durable(
        self,
        locator: object,
        order_handle: object,
        *,
        reason: object,
        request_key: object,
        grants: object,
    ) -> ToolReply:
        if not isinstance(grants, SessionGrantSet):
            raise TypeError("a session grant set is required.")
        self._invoke.requester_context(grants)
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
            expected_definition=wiring.BUDGET_KEY,
            revision="exact",
            verify_operation=self._verify_binding,
        )
        if resolved.definition != wiring.BUDGET_KEY:
            raise DurableResolveRefused("definition")
        return self._invoke.invoke_durable(
            order_handle,
            resolved.ref,
            reason=reason,
            request_key=request_key,
            grants=grants,
        )

    def _verify_binding(self, pin: VerifiedOperationPin) -> None:
        """Refuse unless the verified pin names the exact execution binding."""
        contract = self._invoke.contract
        action = contract.action
        linked = contract.linked
        if (
            pin.operation.kind != "Action"
            or (pin.operation.identity, pin.operation.version) != (action.identity, action.version)
            or contract.bound.action != action
        ):
            raise DurableResolveRefused("binding")
        loaded_action = linked.definitions.get(action.identity)
        if (
            loaded_action is None
            or loaded_action.definition.version != action.version
            or _source_digest(loaded_action.definition.declaration) != pin.artifact_digest
        ):
            raise DurableResolveRefused("binding")
        expected: set[tuple[str, str]] = set()
        for write in contract.bound.writes:
            expected.add((write.resource.identity, write.resource.version))
        for call in contract.bound.calls:
            expected.add((call.callee.identity, call.callee.version))
        pinned: set[tuple[str, str]] = set()
        for dependency in pin.dependencies:
            loaded = linked.definitions.get(dependency.identity)
            if (
                loaded is None
                or loaded.definition.version != dependency.version
                or _source_digest(loaded.definition.declaration) != dependency.digest
            ):
                raise DurableResolveRefused("binding")
            pinned.add((dependency.identity, dependency.version))
        if pinned != expected:
            raise DurableResolveRefused("binding")


__all__ = ["ActionBudgetDurableInvoker", "ActionBudgetLocatorIssuer", "budget_read_authority"]
