"""Host-fixed wiring shared by the invoke and preview business tools.

One contract pins the Action, its dependency reads, its field-write claims
and its scopes. The trusted parent builds it once and hands the same object
to the invoke gate and to the read-only preview gate, so a preview judges
exactly the plan an invoke would stage — never a caller-assembled variant.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast

from codology.actions.audit import AuditRecorder
from codology.actions.binding import BoundAction
from codology.actions.engine import ScopedEngineProvider
from codology.actions.waiting import AwaitingExecution
from codology.host.authority.policy import PermissionClaim
from codology.host.invoke_limit import expected_read_definitions
from codology.model.linking import LinkedDeclarations
from codology.model.snapshot import DefinitionKey


@dataclass(frozen=True, slots=True)
class InvokeContract:
    """Host-fixed wiring for one invoke action, its claims and its read set."""

    action: DefinitionKey
    order: DefinitionKey
    budget: DefinitionKey
    linked: LinkedDeclarations
    bound: BoundAction
    provider: ScopedEngineProvider
    claims: tuple[PermissionClaim, ...]
    read_claims: Mapping[DefinitionKey, PermissionClaim]
    write_claims: Mapping[DefinitionKey, tuple[PermissionClaim, ...]]
    record_claim: PermissionClaim
    scopes: tuple[str, ...]
    currency: str
    amount_parameter: str | None = "amount"
    limit: DefinitionKey | None = None
    seal_pending: Callable[[AwaitingExecution], str] | None = None
    audit_recorder: AuditRecorder | None = None

    def __post_init__(self) -> None:
        if self.audit_recorder is not None and not isinstance(
            cast(object, self.audit_recorder), AuditRecorder
        ):
            raise TypeError("audit_recorder must implement the audit recorder seam.")
        for key in (self.action, self.order, self.budget, self.limit):
            if key is not None and type(key) is not DefinitionKey:
                raise TypeError("invoke contract keys must be version-explicit.")
        claims = tuple(self.claims)
        if not claims or any(type(claim) is not PermissionClaim for claim in claims):
            raise ValueError("claims must hold at least one PermissionClaim.")
        primaries = tuple(claim for claim in claims if claim.definition == self.action.identity)
        if len(primaries) != 1:
            raise ValueError("the invoke action needs exactly one primary claim.")
        if any(claim.permission == self.record_claim.permission for claim in claims):
            raise ValueError("record display authority must not be an invoke claim.")
        if type(self.record_claim) is not PermissionClaim:
            raise TypeError("record_claim must be a PermissionClaim.")
        if self.record_claim.definition != self.action.identity:
            raise ValueError("record display must name the original action.")
        reads = dict(self.read_claims)
        expected_reads = expected_read_definitions(self.order, self.budget, self.limit)
        if set(reads) != expected_reads:
            raise ValueError("read grants must cover exactly the invoke read set.")
        for key, claim in reads.items():
            if type(key) is not DefinitionKey or type(claim) is not PermissionClaim:
                raise TypeError("read claims must be keyed by pinned definitions.")
            if claim.definition != key.identity or claim.action != "read":
                raise ValueError("a read claim must name its own definition and read action.")
        write_claims = {
            key: tuple(resource_claims) for key, resource_claims in self.write_claims.items()
        }
        if not self.bound.session or set(write_claims) != set(self.bound.session.writes):
            raise ValueError("write claims must cover exactly the enlisted write set.")
        for key, claims_for_resource in write_claims.items():
            if type(key) is not DefinitionKey or not claims_for_resource:
                raise ValueError("each enlisted resource needs explicit field-write claims.")
            if (
                len(set(claims_for_resource)) != len(claims_for_resource)
                or any(type(claim) is not PermissionClaim for claim in claims_for_resource)
                or any(claim.definition != key.identity for claim in claims_for_resource)
            ):
                raise ValueError("field-write claims must be distinct and name their resource.")
            resource = self.provider.resources.get(key.identity)
            codec_lookup = getattr(self.provider, "codec_for", None)
            codec = codec_lookup(key) if callable(codec_lookup) else None
            mapped_fields = getattr(codec, "fields", None)
            columns: set[str] = (
                set(cast(Mapping[str, object], mapped_fields))
                if isinstance(mapped_fields, Mapping)
                else set(resource.columns)
                if resource is not None
                else set()
            )
            if resource is None or any(
                claim.action not in columns for claim in claims_for_resource
            ):
                raise ValueError("field-write claims must name mapped logical fields.")
        money_parameter = self.amount_parameter
        if money_parameter is not None and (
            not isinstance(cast(object, money_parameter), str)
            or not money_parameter.strip()
            or money_parameter in {"order", "budget", "limit", "reason"}
        ):
            raise ValueError("amount_parameter must name a distinct Action input or be None.")
        scopes = tuple(self.scopes)
        if not scopes or len(set(scopes)) != len(scopes):
            raise ValueError("scopes must hold distinct, explicit scope names.")
        if not isinstance(cast(object, self.currency), str) or not self.currency.strip():
            raise ValueError("currency must be a pinned, non-empty string.")
        object.__setattr__(self, "claims", claims)
        object.__setattr__(self, "read_claims", MappingProxyType(reads))
        object.__setattr__(self, "write_claims", MappingProxyType(write_claims))
        object.__setattr__(self, "scopes", scopes)
