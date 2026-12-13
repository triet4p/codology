"""Optional limit dependency resolution for host invoke.

One invoke contract may pin a second dependency read beside its order and
budget reads: a Finance limit source the business handler follows instead of
the legacy budget ceiling. This module owns that optional dependency — its
tool field, argument key and read-claim expectation, handle and issued-ref
resolution, and the permission, read-grant, Action-parameter and commit-time
reauthorization threading — plus the dependency-read context and tool surface
construction it integrates with. Resolvers return a refusal reason instead of
raising so the caller keeps owning the uniform host refusal type; every
authorization below is a fresh live check through the supplied ports, never a
value built from tool arguments.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

from codology.host.authority.policy import HostAuthorityDecision, PermissionClaim
from codology.host.authority.session import SessionGrantSet
from codology.host.rpc import HostToolDefinition
from codology.model.snapshot import DefinitionKey
from codology.read.query import (
    Principal,
    ReadGrant,
    VersionedRef,
    is_issued_ref,
    issued_provenance,
)

if TYPE_CHECKING:
    from codology.host.invoke_contract import InvokeContract

LimitRefusalReason = Literal["definition", "scope"]

AuthorizeRead = Callable[[DefinitionKey, PermissionClaim, SessionGrantSet], HostAuthorityDecision]
AuthorizeInvoke = Callable[[Mapping[str, object], SessionGrantSet], HostAuthorityDecision]
CheckedGrant = Callable[[DefinitionKey, HostAuthorityDecision], ReadGrant]
RefFor = Callable[[str, DefinitionKey, SessionGrantSet], VersionedRef[object]]
TextValue = Callable[[object, int], str]


@dataclass(frozen=True, slots=True)
class LimitPorts:
    """Live read and text collaborators used to resolve the limit dependency."""

    authorize_read: AuthorizeRead
    ref_for: RefFor
    text: TextValue
    text_maximum: int


@dataclass(frozen=True, slots=True)
class ResolvedLimit:
    """One authorized limit decision and, outside resume contexts, its issued ref."""

    definition: DefinitionKey
    decision: HostAuthorityDecision
    ref: VersionedRef[object] | None = None

    def permissions(self) -> frozenset[str]:
        """Return the permissions carried by the limit read decision."""
        return self.decision.principal.permissions


def expected_read_definitions(
    order: DefinitionKey, budget: DefinitionKey, limit: DefinitionKey | None
) -> set[DefinitionKey]:
    """Return the exact dependency read set, including the optional limit."""
    reads = {order, budget}
    if limit is not None:
        reads.add(limit)
    return reads


def invoke_argument_keys(amount_parameter: str | None, limit: DefinitionKey | None) -> set[str]:
    """Return the exact invoke argument keys for a contract's optional fields."""
    keys = {"order_handle", "budget_handle", "reason", "request_key"}
    if amount_parameter is not None:
        keys.add("amount_minor")
    if limit is not None:
        keys.add("limit_handle")
    return keys


def invoke_tool_definition(contract: InvokeContract, tool_name: str) -> HostToolDefinition:
    """Build the one invoke tool definition for a contract's optional fields."""
    properties: dict[str, object] = {
        "order_handle": {"type": "string"},
        "budget_handle": {"type": "string"},
        "reason": {"type": "string"},
        "request_key": {"type": "string"},
    }
    required = ["order_handle", "budget_handle", "reason", "request_key"]
    if contract.amount_parameter is not None:
        properties["amount_minor"] = {"type": "integer"}
        required.append("amount_minor")
    if contract.limit is not None:
        properties["limit_handle"] = {"type": "string"}
        required.append("limit_handle")
    return HostToolDefinition(
        name=tool_name,
        description=(
            "Invoke one allowlisted business action for the bound host session "
            "using handles issued by earlier authorized reads; a repeated "
            "request key returns the stored execution without running handlers."
        ),
        parameters={
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    )


def issued_scope_refusal(
    ref: VersionedRef[object], tenant: str, scopes: tuple[str, ...]
) -> LimitRefusalReason | None:
    """Return the scope refusal when an issued ref sits outside tenant/scopes."""
    provenance = issued_provenance(ref)
    if provenance is None or provenance.tenant != tenant or set(provenance.scopes) != set(scopes):
        return "scope"
    return None


def authorize_limit(
    limit: DefinitionKey | None,
    read_claims: Mapping[DefinitionKey, PermissionClaim],
    authorize_read: AuthorizeRead,
    grants: SessionGrantSet,
) -> ResolvedLimit | None:
    """Authorize the optional limit read without resolving a ref (resume contexts)."""
    if limit is None:
        return None
    return ResolvedLimit(limit, authorize_read(limit, read_claims[limit], grants))


def resolve_limit_handle(
    contract: InvokeContract,
    arguments: Mapping[str, object],
    grants: SessionGrantSet,
    ports: LimitPorts,
) -> ResolvedLimit | None:
    """Authorize the optional limit read and resolve its handle to an issued ref."""
    limit = contract.limit
    if limit is None:
        return None
    decision = ports.authorize_read(limit, contract.read_claims[limit], grants)
    ref = ports.ref_for(ports.text(arguments["limit_handle"], ports.text_maximum), limit, grants)
    return ResolvedLimit(limit, decision, ref)


def resolve_issued_limit(
    contract: InvokeContract,
    limit_ref: object,
    grants: SessionGrantSet,
    ports: LimitPorts,
) -> ResolvedLimit | LimitRefusalReason | None:
    """Validate an issued limit ref, authorize its read, and check its scope."""
    limit = contract.limit
    if limit is None:
        return None
    if not is_issued_ref(limit_ref):
        return "definition"
    typed = cast(VersionedRef[object], limit_ref)
    if typed.definition != limit:
        return "definition"
    decision = ports.authorize_read(limit, contract.read_claims[limit], grants)
    if issued_scope_refusal(typed, decision.principal.tenant, contract.scopes) is not None:
        return "scope"
    return ResolvedLimit(limit, decision, typed)


def limit_pair_refusal(
    contract_limit: DefinitionKey | None, limit: ResolvedLimit | None
) -> LimitRefusalReason | None:
    """Return the definition refusal when the limit bundle and contract disagree."""
    if (contract_limit is None) != (limit is None or limit.ref is None):
        return "definition"
    if limit is not None and limit.ref is not None and limit.ref.definition != contract_limit:
        return "definition"
    return None


def limit_permissions(limit: ResolvedLimit | None) -> frozenset[str]:
    """Return the resolved limit decision permissions, or none without a limit."""
    return limit.permissions() if limit is not None else frozenset()


def add_limit_grant(
    read_grants: dict[DefinitionKey, ReadGrant],
    limit: ResolvedLimit | None,
    checked_grant: CheckedGrant,
) -> None:
    """Add the optional limit read grant when a limit was resolved."""
    if limit is not None:
        read_grants[limit.definition] = checked_grant(limit.definition, limit.decision)


def add_limit_parameter(parameters: dict[str, object], limit: ResolvedLimit | None) -> None:
    """Add the optional limit ref Action parameter when one was resolved."""
    if limit is not None and limit.ref is not None:
        parameters["limit"] = limit.ref


def reauthorize_limit(
    limit: ResolvedLimit | None,
    contract: InvokeContract,
    grants: SessionGrantSet,
    ports: LimitPorts,
) -> None:
    """Reauthorize the optional limit read at commit-plan time."""
    if limit is not None:
        ports.authorize_read(limit.definition, contract.read_claims[limit.definition], grants)


def dependency_context(
    contract: InvokeContract,
    authorize_invoke: AuthorizeInvoke,
    ports: LimitPorts,
    checked_grant: CheckedGrant,
    grants: SessionGrantSet,
) -> tuple[Principal, dict[DefinitionKey, ReadGrant]]:
    """Resolve the requester's current action and dependency-read grants."""
    root = authorize_invoke({}, grants)
    order = ports.authorize_read(contract.order, contract.read_claims[contract.order], grants)
    budget = ports.authorize_read(contract.budget, contract.read_claims[contract.budget], grants)
    limit = authorize_limit(contract.limit, contract.read_claims, ports.authorize_read, grants)
    principal = Principal(
        root.principal.identity,
        root.principal.tenant,
        frozenset(
            root.principal.permissions
            | order.principal.permissions
            | budget.principal.permissions
            | limit_permissions(limit)
        ),
    )
    read_grants = {
        contract.order: checked_grant(contract.order, order),
        contract.budget: checked_grant(contract.budget, budget),
    }
    add_limit_grant(read_grants, limit, checked_grant)
    return principal, read_grants
