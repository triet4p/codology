"""Durable live policy authority for one host operation at a time.

The trusted host dispatcher names an operation, a version-explicit target
definition, the declared permissions it needs and the scopes it is allowed to
use. This service rechecks the bound session, reads current membership, role
and permission grants from the authority source, and returns a narrow
``Principal``/``ReadGrant`` or live approval authority for that one check.

Nothing is cached between calls: every authorization goes through the session
registry's live read, which also applies the operator's restore guard. A
committed revocation at the source is therefore visible on the next read, and
an unavailable source, an ambiguous request or a missing grant always denies.
This is authority input for a business gate; it does not run a business gate.

A host may also select one security provider plugin through its plugin
registry. When selected, every authorize and snapshot check additionally
consults that provider's active handle exactly once, with a host-built
:class:`SecurityProviderRequest`, and requires an exact ``True`` verdict
before any authority is returned. The provider is looked up in the registry
on every call, so a deactivated or missing provider denies at once, and the
provider reads its own source live on every consultation: a verdict from an
earlier call is never reused. The provider returns only a verdict — it
cannot mint a ``Principal`` or ``ReadGrant``, substitute one, or waive any
mandatory claim: the host's live grant checks run first and must pass on
their own, and only then does the host mint the narrow decision. A deny, a
missing or inactive handle, an error, or any non-boolean verdict refuses
uniformly, with no backend detail, and leaves the session itself untouched.
For a grant-set snapshot the request carries no operation, definition,
claims or scopes: the provider gate there is a subject/tenant veto over the
whole live grant set, and the per-tuple permission checks of the read gates
still apply to whatever snapshot the host returns.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal, Protocol, cast, final

from codology.actions.decision import ApprovalAuthority
from codology.actions.waiting import RequiredApproval
from codology.host.authority.records import PermissionGrant, RoleGrant
from codology.host.authority.session import (
    HostSession,
    SessionGrantSet,
    SessionRefused,
    SessionRegistry,
)
from codology.model.snapshot import DefinitionKey
from codology.plugins.registry import PluginRegistry
from codology.read.query import Principal, ReadGrant

MAX_TEXT_LENGTH = 256
APPROVAL_OPERATION = "approval"
AUDIT_OPERATION = "audit"
SUPPORTED_OPERATIONS: frozenset[str] = frozenset(
    {"query", "invoke", "write", "record", "function", APPROVAL_OPERATION, AUDIT_OPERATION}
)

PolicyReason = Literal[
    "unknown",
    "binding",
    "expired",
    "identity",
    "authority",
    "revoked",
    "denied",
    "ambiguous",
]


class PolicyRefused(Exception):
    """A uniform refusal; ``reason`` belongs to the protected host audit only."""

    def __init__(self, reason: PolicyReason) -> None:
        super().__init__("host policy did not authorize this operation")
        self.reason = reason


def _checked_text(value: object, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_TEXT_LENGTH
        or value != value.strip()
        or "*" in value
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in value)
    ):
        raise ValueError(f"{label} must be one bounded, explicit value.")
    return value


@dataclass(frozen=True, slots=True)
class PermissionClaim:
    """One declared permission, named by the grant fields that must back it."""

    definition: str
    action: str
    permission: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "definition", _checked_text(self.definition, "definition"))
        object.__setattr__(self, "action", _checked_text(self.action, "action"))
        object.__setattr__(self, "permission", _checked_text(self.permission, "permission"))


@dataclass(frozen=True, slots=True)
class OperationTarget:
    """Host-selected facts for one operation; no value comes from an agent."""

    operation: str
    definition: DefinitionKey
    claims: tuple[PermissionClaim, ...]
    scopes: tuple[str, ...]

    def __post_init__(self) -> None:
        operation = _checked_text(self.operation, "operation")
        if operation not in SUPPORTED_OPERATIONS:
            raise ValueError("operation is not in the supported gate allowlist.")
        if type(self.definition) is not DefinitionKey:
            raise TypeError("definition must be a version-explicit DefinitionKey.")
        _checked_text(self.definition.identity, "definition.identity")
        _checked_text(self.definition.version, "definition.version")
        claims = tuple(self.claims)
        if not claims or any(type(claim) is not PermissionClaim for claim in claims):
            raise ValueError("claims must hold at least one PermissionClaim.")
        scopes = tuple(_checked_text(scope, "scope") for scope in self.scopes)
        if not scopes or len(set(scopes)) != len(scopes):
            raise ValueError("scopes must hold distinct, explicit scope names.")
        object.__setattr__(self, "operation", operation)
        object.__setattr__(self, "claims", claims)
        object.__setattr__(self, "scopes", tuple(sorted(scopes)))

    def primary_claim(self) -> PermissionClaim | None:
        """The single claim naming the target definition, if it is unambiguous."""
        matches = tuple(
            claim for claim in self.claims if claim.definition == self.definition.identity
        )
        return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True, slots=True)
class HostGrantSnapshot:
    """One consistent live grant set for a request-scoped read decision.

    The snapshot carries only facts the authority source returned for the
    verified session. It grants nothing by itself; a read gate still has to
    match an exact operation, definition, action and scope. Its fingerprint
    changes when the live grant set changes, so a bound cursor can be
    invalidated without deriving a grant from the cursor.
    """

    subject: str
    tenant: str
    membership_incarnation: int
    roles: tuple[RoleGrant, ...]
    permissions: tuple[PermissionGrant, ...]

    def __post_init__(self) -> None:
        _checked_text(self.subject, "subject")
        _checked_text(self.tenant, "tenant")
        if type(self.membership_incarnation) is not int or self.membership_incarnation < 1:
            raise ValueError("membership_incarnation must be a positive integer.")
        roles = tuple(self.roles)
        permissions = tuple(self.permissions)
        if any(type(role) is not RoleGrant for role in roles):
            raise TypeError("roles must hold RoleGrant records.")
        if any(type(permission) is not PermissionGrant for permission in permissions):
            raise TypeError("permissions must hold PermissionGrant records.")
        object.__setattr__(self, "roles", roles)
        object.__setattr__(self, "permissions", permissions)

    def permits(self, operation: str, definition: str, action: str, scope: str) -> bool:
        """Whether this live snapshot holds one exact permission tuple."""
        try:
            checked = (
                _checked_text(operation, "operation"),
                _checked_text(definition, "definition"),
                _checked_text(action, "action"),
                _checked_text(scope, "scope"),
            )
        except ValueError:
            return False
        return any(
            (grant.operation, grant.definition, grant.action, grant.scope) == checked
            for grant in self.permissions
        )

    def fingerprint(self) -> str:
        """Stable digest of the live subject, tenant, roles and grants."""
        document = [
            self.subject,
            self.tenant,
            self.membership_incarnation,
            sorted((grant.role_code, grant.scope) for grant in self.roles),
            sorted(
                (grant.operation, grant.definition, grant.action, grant.scope)
                for grant in self.permissions
            ),
        ]
        return sha256(
            json.dumps(
                document,
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class HostAuthorityDecision:
    """Narrow authority produced for one successful operation check."""

    principal: Principal
    read_grant: ReadGrant
    roles: frozenset[str]
    scopes: tuple[str, ...]
    operation: str
    revision: str


@dataclass(frozen=True, slots=True)
class SecurityProviderRequest:
    """The host-built facts one provider consultation may decide on.

    Every field is copied from the host's live session read and the
    host-selected operation target; nothing comes from a caller or from the
    provider. The request carries no ``Principal``, ``ReadGrant``, grant or
    session value, so a provider cannot answer by handing authority back.
    For a grant-set snapshot, ``operation`` and ``definition`` are ``None``
    and ``claims`` and ``scopes`` are empty.
    """

    subject: str
    tenant: str
    revision: str
    operation: str | None
    definition: DefinitionKey | None
    claims: tuple[PermissionClaim, ...]
    scopes: tuple[str, ...]

    def __post_init__(self) -> None:
        _checked_text(self.subject, "subject")
        _checked_text(self.tenant, "tenant")
        _checked_text(self.revision, "revision")
        if self.operation is not None:
            _checked_text(self.operation, "operation")
        if self.definition is not None:
            if type(self.definition) is not DefinitionKey:
                raise TypeError("definition must be a version-explicit DefinitionKey.")
            _checked_text(self.definition.identity, "definition.identity")
            _checked_text(self.definition.version, "definition.version")
        claims = tuple(self.claims)
        if any(type(claim) is not PermissionClaim for claim in claims):
            raise TypeError("claims must hold PermissionClaim records.")
        scopes = tuple(_checked_text(scope, "scope") for scope in self.scopes)
        if len(set(scopes)) != len(scopes):
            raise ValueError("scopes must be distinct.")
        object.__setattr__(self, "claims", claims)
        object.__setattr__(self, "scopes", scopes)


class SecurityProvider(Protocol):
    """A host-selected plugin handle consulted through the host policy gate.

    Implementations answer exactly ``True`` to allow this one operation or
    ``False`` to deny it; anything else, and any error, is treated by the
    host as a refusal. A provider reads its own policy source on every call
    and must not cache a verdict for reuse by a later operation.
    """

    def decide(self, request: SecurityProviderRequest) -> bool:
        """Return the provider's verdict for this one host-built request."""
        ...


@final
class HostPolicyAuthority:
    """Reads live host policy and builds narrow core authority values.

    The host may select one security provider by naming its plugin ID in a
    :class:`~codology.plugins.registry.PluginRegistry` it owns; registration,
    allowlisting and activation stay registry acts, and this authority only
    looks the active handle up, per call, by that ID.
    """

    def __init__(
        self,
        sessions: object,
        *,
        provider_registry: object = None,
        provider_id: object = None,
    ) -> None:
        if not isinstance(sessions, SessionRegistry):
            raise TypeError("a session registry owned by the host parent is required.")
        if (provider_registry is None) != (provider_id is None):
            raise ValueError(
                "a security provider selection needs both its registry and its plugin ID."
            )
        if provider_registry is not None and not isinstance(provider_registry, PluginRegistry):
            raise TypeError("a security provider must be selected through a plugin registry.")
        self._sessions = sessions
        self._provider_registry: PluginRegistry | None = provider_registry
        self._provider_id: str | None = (
            _checked_text(provider_id, "provider_id") if provider_id is not None else None
        )

    def authorize(
        self,
        ticket: HostSession,
        *,
        child: object,
        channel: object,
        target: OperationTarget,
    ) -> HostAuthorityDecision:
        """Recheck the session and return authority valid for this call only."""
        checked = self._check_target(target)
        try:
            live = self._sessions.authorize(ticket, child=child, channel=channel)
        except SessionRefused as refusal:
            raise PolicyRefused(refusal.reason) from None
        primary = self._check_claims(live, checked)
        self._provider_gate(
            SecurityProviderRequest(
                subject=live.subject,
                tenant=live.tenant,
                revision=str(live.membership_incarnation),
                operation=checked.operation,
                definition=checked.definition,
                claims=checked.claims,
                scopes=checked.scopes,
            )
        )
        return self._build_decision(live, checked, primary)

    def snapshot(
        self,
        ticket: HostSession,
        *,
        child: object,
        channel: object,
    ) -> HostGrantSnapshot:
        """Return one consistent live grant set for a request-scoped read gate."""
        if not isinstance(cast(object, ticket), HostSession):
            raise PolicyRefused("binding")
        try:
            live = self._sessions.authorize(ticket, child=child, channel=channel)
        except SessionRefused as refusal:
            raise PolicyRefused(refusal.reason) from None
        self._provider_gate(
            SecurityProviderRequest(
                subject=live.subject,
                tenant=live.tenant,
                revision=str(live.membership_incarnation),
                operation=None,
                definition=None,
                claims=(),
                scopes=(),
            )
        )
        try:
            return HostGrantSnapshot(
                live.subject,
                live.tenant,
                live.membership_incarnation,
                live.roles,
                live.permissions,
            )
        except (TypeError, ValueError):
            raise PolicyRefused("denied") from None

    def approval_provider(
        self,
        ticket: HostSession,
        *,
        child: object,
        channel: object,
        definition: DefinitionKey,
        action: str,
    ) -> HostApprovalAuthorityProvider:
        """Bind a callback provider to one approver session and action."""
        return HostApprovalAuthorityProvider(
            self, ticket, child=child, channel=channel, definition=definition, action=action
        )

    def _check_target(self, target: object) -> OperationTarget:
        if not isinstance(target, OperationTarget):
            raise PolicyRefused("denied")
        try:
            _checked_text(target.operation, "operation")
            _checked_text(target.definition.identity, "definition.identity")
            _checked_text(target.definition.version, "definition.version")
            for claim in target.claims:
                PermissionClaim(claim.definition, claim.action, claim.permission)
            for scope in target.scopes:
                _checked_text(scope, "scope")
        except (TypeError, ValueError):
            raise PolicyRefused("denied") from None
        return target

    def _provider_gate(self, request: SecurityProviderRequest) -> None:
        """Consult the selected provider once; any non-allow outcome refuses.

        Without a provider selection this gate does not exist and the host's
        live checks alone decide. With one, the active handle is resolved
        from the registry for this call only: a missing or inactive handle,
        a handle without a callable ``decide``, a raising provider and any
        verdict that is not exactly ``True`` all refuse, and ``False``
        refuses as a denial. Nothing is cached between calls.
        """
        if self._provider_registry is None or self._provider_id is None:
            return
        handle = self._provider_registry.active(self._provider_id)
        if handle is None:
            raise PolicyRefused("authority") from None
        try:
            decide = getattr(handle, "decide", None)
        except Exception:
            raise PolicyRefused("authority") from None
        if not callable(decide):
            raise PolicyRefused("authority") from None
        try:
            verdict = decide(request)
        except Exception:
            raise PolicyRefused("authority") from None
        if type(verdict) is not bool:
            raise PolicyRefused("authority") from None
        if not verdict:
            raise PolicyRefused("denied") from None

    def _check_claims(self, live: SessionGrantSet, target: OperationTarget) -> PermissionClaim:
        """Require every mandatory claim at every scope in the live grants."""
        granted = {
            (grant.operation, grant.definition, grant.action, grant.scope)
            for grant in live.permissions
        }
        for claim in target.claims:
            for scope in target.scopes:
                if (target.operation, claim.definition, claim.action, scope) not in granted:
                    raise PolicyRefused("denied")
        primary = target.primary_claim()
        if primary is None:
            raise PolicyRefused("ambiguous")
        return primary

    def _build_decision(
        self, live: SessionGrantSet, target: OperationTarget, primary: PermissionClaim
    ) -> HostAuthorityDecision:
        try:
            principal = Principal(
                identity=live.subject,
                tenant=live.tenant,
                permissions=frozenset(claim.permission for claim in target.claims),
            )
            read_grant = ReadGrant(
                principal=live.subject,
                definition=target.definition,
                tenant=live.tenant,
                scopes=target.scopes,
                permission=primary.permission,
            )
        except (TypeError, ValueError):
            raise PolicyRefused("denied") from None
        roles = frozenset(grant.role_code for grant in live.roles if grant.scope in target.scopes)
        return HostAuthorityDecision(
            principal=principal,
            read_grant=read_grant,
            roles=roles,
            scopes=target.scopes,
            operation=target.operation,
            revision=str(live.membership_incarnation),
        )


def _revoked_approval(tenant: object) -> ApprovalAuthority:
    checked = tenant if isinstance(tenant, str) and tenant else "unavailable"
    return ApprovalAuthority(
        roles=frozenset(),
        permissions=frozenset(),
        tenant=checked,
        scopes=(),
        revoked=True,
        revision=None,
    )


@final
class HostApprovalAuthorityProvider:
    """Supplies freshly read approver authority to the existing callback gate."""

    def __init__(
        self,
        policy: object,
        ticket: HostSession,
        *,
        child: object,
        channel: object,
        definition: DefinitionKey,
        action: str,
    ) -> None:
        if not isinstance(policy, HostPolicyAuthority) or type(definition) is not DefinitionKey:
            raise TypeError("a host policy and a version-explicit definition are required.")
        self._policy = policy
        self._ticket = ticket
        self._child = child
        self._channel = channel
        self._definition = definition
        self._action = _checked_text(action, "action")

    def authorize(self, principal: Principal, approval: RequiredApproval) -> ApprovalAuthority:
        """Return current authority, or a revoked result on any refusal."""
        try:
            claim = PermissionClaim(
                definition=self._definition.identity,
                action=self._action,
                permission=_checked_text(approval.permission, "approval.permission"),
            )
            target = OperationTarget(
                operation=APPROVAL_OPERATION,
                definition=self._definition,
                claims=(claim,),
                scopes=approval.scope,
            )
            decision = self._policy.authorize(
                self._ticket, child=self._child, channel=self._channel, target=target
            )
            if (
                principal.identity != decision.principal.identity
                or principal.tenant != decision.principal.tenant
                or decision.principal.tenant != approval.tenant
            ):
                return _revoked_approval(principal.tenant)
            return ApprovalAuthority(
                roles=decision.roles,
                permissions=decision.principal.permissions,
                tenant=decision.principal.tenant,
                scopes=decision.scopes,
                revoked=False,
                revision=decision.revision,
            )
        except (PolicyRefused, SessionRefused, TypeError, ValueError):
            tenant = principal.tenant
            return _revoked_approval(tenant)


__all__ = [
    "APPROVAL_OPERATION",
    "AUDIT_OPERATION",
    "SUPPORTED_OPERATIONS",
    "HostApprovalAuthorityProvider",
    "HostAuthorityDecision",
    "HostGrantSnapshot",
    "HostPolicyAuthority",
    "OperationTarget",
    "PermissionClaim",
    "PolicyReason",
    "PolicyRefused",
    "SecurityProvider",
    "SecurityProviderRequest",
]
