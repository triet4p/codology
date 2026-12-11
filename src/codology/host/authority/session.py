"""In-memory host sessions bound to a verified subject and one child channel.

A session is opened only from a :class:`codology.host.authority.login.LoginIdentity`
returned by the trusted console login path. The parent process keeps the
binding in memory: internal subject ID, credential epoch, active membership
incarnation, tenant and the child/channel that may use the session. Grants are
never copied into the session: each check reads the current authority source
and returns a fresh, narrow grant snapshot for the caller.

The ticket is an empty in-process object. It has no session ID, no bearer or
refresh token, no fields and no serial form; object identity in this registry
is the only handle. A different registry, child, channel or process cannot
reconstruct it. Losing the binding, logout, closing the registry or restarting
the process ends the session; no session state is persisted.

Idle time is extended only by an explicit launcher user activity call, never by
an ordinary authorization check from a background tool or model call. The
clock must be monotonic; ``time.monotonic`` is the default and tests inject a
monotonic fake. This module is a host primitive: it neither starts nor speaks
to a child, and it does not claim OS isolation from another process running
under the same account.
"""

from __future__ import annotations

import math
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, NoReturn, final

from codology.host.authority.login import LoginIdentity, RestoreGuard
from codology.host.authority.records import PermissionGrant, RoleGrant
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.store import AuthorityStore

IDLE_TIMEOUT_SECONDS = 900.0
ABSOLUTE_TIMEOUT_SECONDS = 28_800.0

SessionReason = Literal["unknown", "binding", "expired", "identity", "authority", "revoked"]


class SessionError(Exception):
    """Base class for host session failures."""


class SessionRefused(SessionError):
    """A uniform refusal; the reason is for the host's protected audit only."""

    reason: SessionReason

    def __init__(self, reason: SessionReason) -> None:
        super().__init__("session is not accepted")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class SessionGrantSet:
    """One live grant snapshot produced for a single successful check."""

    subject: str
    tenant: str
    membership_incarnation: int
    roles: tuple[RoleGrant, ...]
    permissions: tuple[PermissionGrant, ...]


@final
class HostSession:
    """Opaque in-process handle: no fields, no identifier, no wire form."""

    __slots__ = ()

    def __reduce__(self) -> NoReturn:
        raise TypeError("host sessions cannot be serialized.")


@dataclass(slots=True)
class _SessionState:
    subject: str
    tenant: str
    child: str
    channel: str
    credential_epoch: int
    membership_incarnation: int
    created_at: float
    last_activity_at: float


def _binding_text(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 256:
        raise SessionRefused("binding")
    if value.strip() != value or any(ord(character) < 32 for character in value):
        raise SessionRefused("binding")
    return value


def _positive_epoch(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise SessionRefused("identity")
    return value


@final
class SessionRegistry:
    """The runtime-local session table owned by the trusted host parent."""

    def __init__(
        self,
        authority: AuthorityStore,
        *,
        clock: Callable[[], float] = time.monotonic,
        restore_guard: RestoreGuard | None = None,
    ) -> None:
        self._authority = authority
        self._clock = clock
        self._restore_guard = restore_guard
        self._sessions: dict[HostSession, _SessionState] = {}

    @property
    def active_count(self) -> int:
        """Number of sessions still held in this runtime instance."""
        return len(self._sessions)

    def open(
        self,
        identity: object,
        *,
        tenant: object,
        child: object,
        channel: object,
    ) -> HostSession:
        """Bind a verified login identity to one tenant and one child channel.

        The tenant is an explicit selector that must already be an active
        membership of the verified subject; it is never an agent assertion and
        has no default. Credentials and grants are not accepted here.
        """
        if not isinstance(identity, LoginIdentity):
            raise SessionRefused("identity")
        subject = _binding_text(identity.account_id)
        epoch = _positive_epoch(identity.credential_epoch)
        selected_tenant = _binding_text(tenant)
        bound_child = _binding_text(child)
        bound_channel = _binding_text(channel)
        now = self._now()
        self._assert_restore_clean()
        try:
            grants = self._live_grants(subject, selected_tenant, epoch, None)
        except (AuthorityStoreError, sqlite3.Error):
            raise SessionRefused("authority") from None
        ticket = HostSession()
        self._sessions[ticket] = _SessionState(
            subject=subject,
            tenant=selected_tenant,
            child=bound_child,
            channel=bound_channel,
            credential_epoch=epoch,
            membership_incarnation=grants.membership_incarnation,
            created_at=now,
            last_activity_at=now,
        )
        return ticket

    def authorize(self, ticket: HostSession, *, child: object, channel: object) -> SessionGrantSet:
        """Recheck the binding, limits and live authority; return fresh grants.

        This call never extends the idle window, so background tool or model
        activity cannot keep a session alive.
        """
        return self._check(ticket, child=child, channel=channel, touch=False)

    def record_activity(self, ticket: HostSession, *, child: object, channel: object) -> None:
        """Extend idle after an explicit user activity at the trusted launcher."""
        self._check(ticket, child=child, channel=channel, touch=True)

    def logout(self, ticket: object) -> bool:
        """Discard one session; repeated logout is harmless."""
        if not isinstance(ticket, HostSession):
            return False
        return self._sessions.pop(ticket, None) is not None

    def close(self) -> int:
        """Discard every session in this runtime instance (exit/shutdown)."""
        count = len(self._sessions)
        self._sessions.clear()
        return count

    def _check(
        self, ticket: HostSession, *, child: object, channel: object, touch: bool
    ) -> SessionGrantSet:
        state = self._require_state(ticket)
        try:
            checked_child = _binding_text(child)
            checked_channel = _binding_text(channel)
            if checked_child != state.child or checked_channel != state.channel:
                raise SessionRefused("binding")
            now = self._now()
            if now < state.last_activity_at:
                raise SessionRefused("expired")
            if now - state.created_at >= ABSOLUTE_TIMEOUT_SECONDS:
                raise SessionRefused("expired")
            if now - state.last_activity_at >= IDLE_TIMEOUT_SECONDS:
                raise SessionRefused("expired")
            self._assert_restore_clean()
            grants = self._live_grants(
                state.subject,
                state.tenant,
                state.credential_epoch,
                state.membership_incarnation,
            )
            if touch:
                state.last_activity_at = now
            return grants
        except SessionRefused:
            self._discard(ticket)
            raise
        except (AuthorityStoreError, sqlite3.Error):
            self._discard(ticket)
            raise SessionRefused("authority") from None

    def _require_state(self, ticket: object) -> _SessionState:
        if not isinstance(ticket, HostSession):
            raise SessionRefused("unknown")
        state = self._sessions.get(ticket)
        if state is None:
            raise SessionRefused("unknown")
        return state

    def _discard(self, ticket: HostSession) -> None:
        self._sessions.pop(ticket, None)

    def _now(self) -> float:
        try:
            now = float(self._clock())
        except (TypeError, ValueError, OverflowError):
            raise SessionRefused("authority") from None
        if not math.isfinite(now):
            raise SessionRefused("authority")
        return now

    def _assert_restore_clean(self) -> None:
        if self._restore_guard is None:
            return
        try:
            self._restore_guard.assert_restore_clean(self._authority)
        except Exception:
            raise SessionRefused("authority") from None

    def _live_grants(
        self, subject: str, tenant: str, epoch: int, incarnation: int | None
    ) -> SessionGrantSet:
        live = self._authority.authority_for(subject, tenant)
        if live is None:
            raise SessionRefused("revoked")
        if (
            live.account.account_id != subject
            or live.account.status != "active"
            or live.account.credential_epoch != epoch
            or live.tenant.tenant_id != tenant
            or live.tenant.status != "active"
            or live.membership.account_id != subject
            or live.membership.tenant_id != tenant
            or live.membership.status != "active"
            or (incarnation is not None and live.membership.incarnation != incarnation)
        ):
            raise SessionRefused("revoked")
        return SessionGrantSet(
            subject=subject,
            tenant=tenant,
            membership_incarnation=live.membership.incarnation,
            roles=live.roles,
            permissions=live.permissions,
        )


__all__ = [
    "ABSOLUTE_TIMEOUT_SECONDS",
    "HostSession",
    "IDLE_TIMEOUT_SECONDS",
    "SessionError",
    "SessionGrantSet",
    "SessionReason",
    "SessionRefused",
    "SessionRegistry",
]
