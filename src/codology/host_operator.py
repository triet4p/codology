"""Operator entry point that composes login, session, child launch and RPC.

The parent process opens one session from the trusted terminal: it reads the
passphrase without echo, verifies the host-managed credential, requires the
named tenant to be an active membership, binds an in-memory session to one
fresh child/channel pair, launches the pinned OMP child with no provider or
business credential and opens the session-bound RPC channel with a single
non-business tool definition.

The session ticket stays in this parent process. It is never sent to the child,
written to the RPC wire, serialized, logged or used as an agent identity. Each
``check`` rereads the live authority through :class:`~codology.host_session.
SessionRegistry`, refuses an expired or revoked session and closes the child so
a stale ticket cannot be reused. ``close`` is idempotent and terminates the
child before discarding the ticket.

This module is an entry point, not a business gate. It registers no business
tool, sends no prompt, runs no model turn and makes no authentication decision
beyond calling the existing login, session, launcher and RPC primitives.
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, final
from uuid import uuid4

from codology.host_authority import AuthorityStore
from codology.host_authority_records import ActiveAuthority
from codology.host_authority_schema import AuthorityStoreError
from codology.host_bootstrap import OperatorConsole, OperatorPrerequisiteError
from codology.host_launcher import LaunchProfile, LaunchRefused, OmpChild, launch_child
from codology.host_login import (
    DEFAULT_PASSWORD_PROFILE,
    DEFAULT_THROTTLE_PROFILE,
    HostLogin,
    LoginError,
    LoginIdentity,
    LoginRefused,
    PasswordProfile,
    RestoreGuard,
    ThrottleProfile,
)
from codology.host_rpc import HostRpcChannel, HostToolDefinition, RpcRefused
from codology.host_session import (
    HostSession,
    SessionReason,
    SessionRefused,
    SessionRegistry,
)

OPERATOR_TOOL_NAME = "host_operator_status"

OperatorSessionReason = Literal[
    "terminal",
    "credentials",
    "authority",
    "membership",
    "launch",
    "protocol",
    "session",
    "expired",
    "revoked",
    "channel",
    "closed",
    "configuration",
]

_OPERATOR_TOOLS: tuple[HostToolDefinition, ...] = (
    HostToolDefinition(
        name=OPERATOR_TOOL_NAME,
        description="Report a fixed non-business token for the bound host operator session.",
        parameters={
            "type": "object",
            "properties": {"nonce": {"type": "string"}},
            "required": ["nonce"],
            "additionalProperties": False,
        },
    ),
)


class OperatorSessionError(Exception):
    """Base class for operator session entry-point failures."""


class OperatorSessionRefused(OperatorSessionError):
    """A uniform refusal; ``reason`` belongs to the protected host audit only."""

    reason: OperatorSessionReason

    def __init__(self, reason: OperatorSessionReason) -> None:
        super().__init__("operator session was not accepted")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class OperatorSessionRequest:
    """Operator-supplied selectors; the passphrase is never a field here."""

    login_name: str
    tenant_id: str
    workspace: Path
    executable: str = "omp"


@dataclass(frozen=True, slots=True)
class OperatorSessionReceipt:
    """Non-secret facts observed when the session and channel were opened."""

    subject: str
    tenant: str
    membership_incarnation: int
    credential_epoch: int
    child_id: str
    channel_id: str
    child_version: str
    protocol_version: int
    registered_tools: tuple[str, ...]
    provider_credential_channel: Literal["none"] = "none"


@dataclass(frozen=True, slots=True)
class OperatorSessionStatus:
    """Non-secret state of one parent-held session at close or check time."""

    state: Literal["open", "checked", "closed"]
    subject: str
    tenant: str
    membership_incarnation: int
    credential_epoch: int
    child_closed: bool


def _session_reason(reason: SessionReason) -> OperatorSessionReason:
    if reason == "expired":
        return "expired"
    if reason in ("revoked", "identity"):
        return "revoked"
    if reason == "authority":
        return "authority"
    if reason == "binding":
        return "configuration"
    return "closed"


def _poll_closed(child: OmpChild) -> bool:
    try:
        return child.process.poll() is not None
    except (OSError, ValueError):
        return False


def _close_resources(channel: HostRpcChannel | None, child: OmpChild | None) -> None:
    if channel is not None:
        with contextlib.suppress(Exception):
            channel.close()
    if child is not None:
        with contextlib.suppress(Exception):
            child.close()


@final
class OperatorSession:
    """One single-use parent-held session: open, check and close.

    The instance keeps the H05 ticket and the live child/channel in memory
    only. It can be opened once; a later session needs a new instance and a new
    login. The passphrase is read from the supplied trusted console and is
    never stored on the instance.
    """

    def __init__(
        self,
        authority: AuthorityStore,
        console: OperatorConsole,
        guard_path: str | Path,
        *,
        clock: Callable[[], float] = time.monotonic,
        password_profile: PasswordProfile = DEFAULT_PASSWORD_PROFILE,
        throttle: ThrottleProfile = DEFAULT_THROTTLE_PROFILE,
        restore_guard: RestoreGuard | None = None,
    ) -> None:
        self._authority = authority
        self._console = console
        self._login = HostLogin(
            authority,
            guard_path,
            profile=password_profile,
            throttle=throttle,
            restore_guard=restore_guard,
        )
        self._registry = SessionRegistry(authority, clock=clock, restore_guard=restore_guard)
        self._ticket: HostSession | None = None
        self._child: OmpChild | None = None
        self._channel: HostRpcChannel | None = None
        self._receipt: OperatorSessionReceipt | None = None
        self._closed = True
        self._child_closed = False

    def __enter__(self) -> OperatorSession:
        return self

    def __exit__(self, *_exc: object) -> None:
        if not self._closed:
            self._release()

    def open(self, request: OperatorSessionRequest) -> OperatorSessionReceipt:
        """Authenticate, require the membership, spawn one child and bind it."""
        if self._receipt is not None:
            raise OperatorSessionRefused("configuration")
        self._require_terminal()
        secret = self._read_secret()
        identity = self._login_identity(request.login_name, secret)
        self._require_membership(identity, request.tenant_id)

        child_id = "child-" + uuid4().hex
        channel_id = "channel-" + uuid4().hex
        try:
            ticket = self._registry.open(
                identity,
                tenant=request.tenant_id,
                child=child_id,
                channel=channel_id,
            )
        except SessionRefused as refused:
            raise OperatorSessionRefused(_session_reason(refused.reason)) from None

        child: OmpChild | None = None
        channel: HostRpcChannel | None = None
        try:
            child = launch_child(
                LaunchProfile(
                    workspace=request.workspace,
                    child_id=child_id,
                    channel_id=channel_id,
                    executable=request.executable,
                    provider_credentials="none",
                )
            )
            channel = HostRpcChannel(child, self._registry, ticket, _OPERATOR_TOOLS)
            observation = channel.open()
            grants = self._registry.authorize(ticket, child=child_id, channel=channel_id)
        except SessionRefused as refused:
            _close_resources(channel, child)
            self._registry.logout(ticket)
            raise OperatorSessionRefused(_session_reason(refused.reason)) from None
        except BaseException as error:
            _close_resources(channel, child)
            self._registry.logout(ticket)
            if isinstance(error, LaunchRefused):
                raise OperatorSessionRefused("launch") from None
            if isinstance(error, RpcRefused):
                raise OperatorSessionRefused(
                    "revoked" if error.reason == "session" else "protocol"
                ) from None
            raise

        self._ticket = ticket
        self._child = child
        self._channel = channel
        self._closed = False
        receipt = OperatorSessionReceipt(
            subject=grants.subject,
            tenant=grants.tenant,
            membership_incarnation=grants.membership_incarnation,
            credential_epoch=identity.credential_epoch,
            child_id=child_id,
            channel_id=channel_id,
            child_version=child.observation.version,
            protocol_version=observation.protocol_version,
            registered_tools=observation.registered_tools,
        )
        self._receipt = receipt
        return receipt

    def check(self) -> OperatorSessionStatus:
        """Reread live authority and refuse an expired, revoked or lost session."""
        ticket = self._ticket
        child = self._child
        receipt = self._receipt
        if ticket is None or child is None or receipt is None or self._closed:
            raise OperatorSessionRefused("closed")
        if not _poll_open(child):
            self._release()
            raise OperatorSessionRefused("channel")
        try:
            grants = self._registry.authorize(
                ticket, child=child.child_id, channel=child.channel_id
            )
        except SessionRefused as refused:
            self._release()
            raise OperatorSessionRefused(_session_reason(refused.reason)) from None
        return OperatorSessionStatus(
            state="checked",
            subject=grants.subject,
            tenant=grants.tenant,
            membership_incarnation=grants.membership_incarnation,
            credential_epoch=receipt.credential_epoch,
            child_closed=False,
        )

    def close(self) -> OperatorSessionStatus:
        """Close the channel/child and discard the ticket; safe to repeat."""
        receipt = self._receipt
        if receipt is None:
            raise OperatorSessionRefused("closed")
        if not self._closed:
            self._release()
        return OperatorSessionStatus(
            state="closed",
            subject=receipt.subject,
            tenant=receipt.tenant,
            membership_incarnation=receipt.membership_incarnation,
            credential_epoch=receipt.credential_epoch,
            child_closed=self._child_closed,
        )

    def _release(self) -> None:
        child = self._child
        _close_resources(self._channel, child)
        if self._ticket is not None:
            self._registry.logout(self._ticket)
        self._child_closed = child is not None and _poll_closed(child)
        self._ticket = None
        self._child = None
        self._channel = None
        self._closed = True

    def _require_terminal(self) -> None:
        try:
            trusted = self._console.trusted
        except (AttributeError, OSError, ValueError):
            trusted = False
        if trusted is not True:
            raise OperatorSessionRefused("terminal")

    def _read_secret(self) -> str:
        try:
            secret = self._console.read_secret("Passphrase: ")
        except (EOFError, OSError, OperatorPrerequisiteError):
            raise OperatorSessionRefused("terminal") from None
        if not secret:
            raise OperatorSessionRefused("credentials")
        return secret

    def _login_identity(self, login_name: str, secret: str) -> LoginIdentity:
        try:
            return self._login.login(login_name, secret)
        except LoginRefused:
            raise OperatorSessionRefused("credentials") from None
        except LoginError:
            raise OperatorSessionRefused("authority") from None
        except (AuthorityStoreError, sqlite3.Error):
            raise OperatorSessionRefused("authority") from None

    def _require_membership(self, identity: LoginIdentity, tenant: str) -> ActiveAuthority:
        try:
            live = self._authority.authority_for(identity.account_id, tenant)
        except (AuthorityStoreError, sqlite3.Error):
            raise OperatorSessionRefused("authority") from None
        if (
            live is None
            or live.account.status != "active"
            or live.account.credential_epoch != identity.credential_epoch
            or live.tenant.status != "active"
            or live.membership.status != "active"
        ):
            raise OperatorSessionRefused("membership")
        return live


def _poll_open(child: OmpChild) -> bool:
    try:
        return child.process.poll() is None
    except (OSError, ValueError):
        return False


__all__ = [
    "OPERATOR_TOOL_NAME",
    "OperatorSession",
    "OperatorSessionError",
    "OperatorSessionReason",
    "OperatorSessionReceipt",
    "OperatorSessionRefused",
    "OperatorSessionRequest",
    "OperatorSessionStatus",
]
