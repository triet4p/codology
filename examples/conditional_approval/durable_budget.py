"""Host-internal durable issuance for the Action's concrete Budget input.

This lab seam reuses the existing typed query, live read authority, lifecycle
registry and durable issuer. It is deliberately not an RPC or tool surface.
"""

from __future__ import annotations

from codology.host.authority.keys import HostKeyRegistry
from codology.host.authority.policy import HostPolicyAuthority
from codology.host.authority.principal import PrincipalBoundary
from codology.host.authority.session import HostSession
from codology.host.read.authority import HostReadAuthority, HostReadResource
from codology.host.read.durable_issuer import (
    DurableLocatorIssueRefused,
    HostDurableLocatorIssuer,
)
from codology.read.query import OrderBy, SecureQueryProvider, query
from examples.conditional_approval import declarations as d, wiring

BUDGET_READ = "budget.read"
_BUDGET_KEY = "B-1"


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
        self._authority = HostReadAuthority(
            (
                HostReadResource(
                    wiring.BUDGET_KEY,
                    BUDGET_READ,
                    (wiring.SCOPE,),
                    frozenset({"projection", "order", "cursor", "predicate"}),
                    {
                        "projection": ("ceiling", "reserved"),
                        "order": ("ceiling",),
                    },
                ),
            ),
            (),
        )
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
            if not self._keys.permits(
                wiring.BUDGET_KEY, grant.tenant, _BUDGET_KEY
            ):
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


__all__ = ["ActionBudgetLocatorIssuer"]
