"""Live host authorization for one exact guarded Action write plan."""

from collections.abc import Callable, Mapping
from typing import Protocol

from codology.actions.ports import GuardedCreate, GuardedWrite
from codology.actions.waiting import AwaitingExecution
from codology.host.authority.policy import OperationTarget, PermissionClaim, PolicyRefused
from codology.host.authority.principal import BoundaryRefused, PrincipalBoundary
from codology.host.authority.session import HostSession, SessionGrantSet
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal


class _PendingInvokeContract(Protocol):
    @property
    def action(self) -> DefinitionKey: ...

    @property
    def scopes(self) -> tuple[str, ...]: ...


class _PendingInvoke(Protocol):
    @property
    def contract(self) -> _PendingInvokeContract: ...

    def requester_context(self, grants: SessionGrantSet) -> tuple[Principal, object]: ...


def authorize_pending_wait(
    *,
    waiting: AwaitingExecution,
    invoke: _PendingInvoke,
    principal: Principal,
    grants: SessionGrantSet,
) -> None:
    """Recheck the live requester before one approval wait is persisted."""
    authorize_approval_wait(
        waiting=waiting,
        action=invoke.contract.action,
        requester=principal,
        scopes=invoke.contract.scopes,
        reauthorize=lambda: invoke.requester_context(grants)[0],
    )


def authorize_approval_wait(
    *,
    waiting: AwaitingExecution,
    action: DefinitionKey,
    requester: Principal,
    scopes: tuple[str, ...],
    reauthorize: Callable[[], Principal],
) -> None:
    """Recheck the requester before persisting one exact approval wait."""
    approval = waiting.required_approval
    if (
        waiting.action != action
        or waiting.requester.identity != requester.identity
        or waiting.requester.tenant != requester.tenant
        or approval.tenant != requester.tenant
        or set(approval.scope) != set(scopes)
    ):
        raise PermissionError("approval wait authority denied.")
    refreshed = reauthorize()
    if (refreshed.identity, refreshed.tenant) != (requester.identity, requester.tenant):
        raise PermissionError("approval wait authority denied.")


def authorize_guarded_writes(
    *,
    boundary: PrincipalBoundary,
    ticket: HostSession,
    child: str,
    channel: str,
    grants: SessionGrantSet,
    claims: Mapping[DefinitionKey, tuple[PermissionClaim, ...]],
    writes: tuple[GuardedWrite, ...],
    expected_versions: Mapping[tuple[str, str], int],
    tenant: str,
    scopes: tuple[str, ...],
) -> None:
    """Authorize each actual field only when the exact guarded targets match."""
    if len(writes) != len(claims):
        raise PermissionError("resume authority denied.")
    observed: set[str] = set()
    for write in writes:
        definition = next((key for key in claims if key.identity == write.resource), None)
        if (
            definition is None
            or write.resource in observed
            or (write.resource, write.key) not in expected_versions
            or expected_versions[(write.resource, write.key)] != write.expected_version
            or write.tenant != tenant
            or set(write.scopes) != set(scopes)
        ):
            raise PermissionError("resume authority denied.")
        observed.add(write.resource)
        by_field = {claim.action: claim for claim in claims[definition]}
        fields = {assignment.column for assignment in write.changes}
        if not fields or not fields <= by_field.keys():
            raise PermissionError("field write denied.")
        for field in fields:
            try:
                boundary.decide(
                    ticket,
                    child=child,
                    channel=channel,
                    target=OperationTarget(
                        operation="write",
                        definition=definition,
                        claims=(by_field[field],),
                        scopes=scopes,
                    ),
                    declared={},
                    grants=grants,
                )
            except (BoundaryRefused, PolicyRefused):
                raise PermissionError("field write denied.") from None


def authorize_resume_plan(
    *,
    boundary: PrincipalBoundary,
    ticket: HostSession,
    child: str,
    channel: str,
    grants: SessionGrantSet,
    claims: Mapping[DefinitionKey, tuple[PermissionClaim, ...]],
    writes: tuple[GuardedWrite, ...],
    creates: tuple[GuardedCreate, ...] = (),
    scopes: tuple[str, ...],
    waiting: AwaitingExecution,
    reauthorize: Callable[[], Principal],
) -> None:
    """Recheck the requester and authorize the recomputed plan for one resume."""
    # A resumed create is not part of this host plan; never authorize it by
    # omission.
    if creates:
        raise PermissionError("resume authority denied.")
    requester = reauthorize()
    approval = waiting.required_approval
    if (
        requester.identity != waiting.requester.identity
        or requester.tenant != waiting.requester.tenant
        or requester.tenant != approval.tenant
        or set(approval.scope) != set(scopes)
    ):
        raise PermissionError("resume authority denied.")
    expected_versions = {
        (item.identity, item.key): item.version for item in waiting.material_intent.object_versions
    }
    authorize_guarded_writes(
        boundary=boundary,
        ticket=ticket,
        child=child,
        channel=channel,
        grants=grants,
        claims=claims,
        writes=writes,
        expected_versions=expected_versions,
        tenant=waiting.requester.tenant,
        scopes=approval.scope,
    )
