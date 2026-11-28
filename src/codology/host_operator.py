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

A refusal keeps one uniform message for every caller. An operator who needs the
stage of a failure can pass an explicit :class:`OperatorDiagnosticSink` (the
console exposes ``--diagnostics PATH``). Records carry only closed-vocabulary
stages and reasons, sanitized exception class names and a timestamp; they never
carry the passphrase, a stored hash, a token, a raw exception message, a frame,
an account identifier or a tenant selector.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol, final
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

OperatorStage = Literal[
    "configuration",
    "terminal",
    "secret",
    "login",
    "membership",
    "session",
    "launch",
    "rpc",
    "check",
    "close",
]

_DIAGNOSTIC_TOKEN = re.compile(r"[a-z][a-z0-9_.-]{0,63}\Z")
_DIAGNOSTIC_EXCEPTION = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")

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


class OperatorDiagnosticError(OperatorSessionError):
    """An explicit diagnostic sink could not be prepared or written."""


def _diagnostic_token(value: str | None) -> str | None:
    if value is None:
        return None
    return value if _DIAGNOSTIC_TOKEN.fullmatch(value) is not None else "unrecognized"


def _diagnostic_exception(value: str | None) -> str | None:
    if value is None:
        return None
    return value if _DIAGNOSTIC_EXCEPTION.fullmatch(value) is not None else "unrecognized"


def _retry_after(value: float | None) -> float | None:
    if value is None:
        return None
    retry = float(value)
    if not math.isfinite(retry):
        return None
    return round(max(0.0, retry), 3)


@dataclass(frozen=True, slots=True)
class OperatorDiagnostic:
    """One sanitized, non-secret failure fact for an operator-owned sink.

    Values come from closed vocabularies, generated timestamps or exception
    class names. The record never carries a passphrase, stored hash, token,
    raw exception message, protocol frame, account identifier or tenant
    selector, so an operator can share the file without exposing credentials
    or account existence.
    """

    event: Literal["refused", "error"]
    stage: OperatorStage
    reason: str
    detail: str | None
    exception: str | None
    retry_after_seconds: float | None
    occurred_at: str

    def as_record(self) -> dict[str, object]:
        return {
            "event": self.event,
            "stage": self.stage,
            "reason": self.reason,
            "detail": self.detail,
            "exception": self.exception,
            "retry_after_seconds": self.retry_after_seconds,
            "occurred_at": self.occurred_at,
        }


class OperatorDiagnosticSink(Protocol):
    """An operator-owned destination for sanitized refusal diagnostics."""

    def record(self, diagnostic: OperatorDiagnostic) -> None: ...


@final
class OperatorDiagnosticLog:
    """Append sanitized JSON lines to one operator-chosen file.

    The file is created or opened with owner-only ``0o600`` permissions and is
    never overwritten. On platforms whose file model cannot express that mode,
    the deployment owner still protects the path with OS access control. A
    write failure surfaces as :class:`OperatorDiagnosticError`;
    :class:`OperatorSession` suppresses it so a diagnostic problem can never
    replace or mask an authentication refusal.
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._descriptor: int | None = None
        self._open()

    def _open(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(self._path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        except OSError:
            raise OperatorDiagnosticError("diagnostic log could not be opened") from None
        with contextlib.suppress(OSError):
            os.chmod(self._path, 0o600)
        self._descriptor = descriptor

    def record(self, diagnostic: OperatorDiagnostic) -> None:
        descriptor = self._descriptor
        if descriptor is None:
            raise OperatorDiagnosticError("diagnostic log is not open")
        line = json.dumps(diagnostic.as_record(), sort_keys=True, separators=(",", ":"))
        try:
            os.write(descriptor, (line + "\n").encode("utf-8"))
        except OSError:
            raise OperatorDiagnosticError("diagnostic log could not be written") from None

    def close(self) -> None:
        descriptor = self._descriptor
        if descriptor is None:
            return
        self._descriptor = None
        with contextlib.suppress(OSError):
            os.close(descriptor)

    def __enter__(self) -> OperatorDiagnosticLog:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def _diagnostic_event(
    event: Literal["refused", "error"],
    stage: OperatorStage,
    reason: str,
    *,
    detail: str | None = None,
    exception: str | None = None,
    retry_after_seconds: float | None = None,
) -> OperatorDiagnostic:
    return OperatorDiagnostic(
        event=event,
        stage=stage,
        reason=_diagnostic_token(reason) or "unrecognized",
        detail=_diagnostic_token(detail),
        exception=_diagnostic_exception(exception),
        retry_after_seconds=_retry_after(retry_after_seconds),
        occurred_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )


class OperatorSessionRefused(OperatorSessionError):
    """A uniform refusal; diagnostic facts stay off the exception message.

    ``stage``, ``detail``, ``exception`` and ``retry_after_seconds`` are
    closed-vocabulary or class-name facts used by an explicit operator sink.
    They never contain the passphrase, a stored hash, a token, a raw exception
    message, a protocol frame, an account identifier or a tenant selector.
    """

    reason: OperatorSessionReason
    stage: OperatorStage
    detail: str | None
    exception: str | None
    retry_after_seconds: float | None

    def __init__(
        self,
        reason: OperatorSessionReason,
        *,
        stage: OperatorStage = "configuration",
        detail: str | None = None,
        exception: str | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__("operator session was not accepted")
        self.reason = reason
        self.stage = stage
        self.detail = _diagnostic_token(detail)
        self.exception = _diagnostic_exception(exception)
        self.retry_after_seconds = _retry_after(retry_after_seconds)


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
        diagnostics: OperatorDiagnosticSink | None = None,
    ) -> None:
        self._authority = authority
        self._console = console
        self._diagnostics = diagnostics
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
            raise self._fail("configuration", "configuration", detail="already_opened")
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
            raise self._fail(
                "session",
                _session_reason(refused.reason),
                detail=refused.reason,
                exception="SessionRefused",
            ) from None

        child: OmpChild | None = None
        channel: HostRpcChannel | None = None
        stage: OperatorStage = "launch"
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
            stage = "rpc"
            channel = HostRpcChannel(child, self._registry, ticket, _OPERATOR_TOOLS)
            observation = channel.open()
            stage = "session"
            grants = self._registry.authorize(ticket, child=child_id, channel=channel_id)
        except SessionRefused as refused:
            _close_resources(channel, child)
            self._registry.logout(ticket)
            raise self._fail(
                stage,
                _session_reason(refused.reason),
                detail=refused.reason,
                exception="SessionRefused",
            ) from None
        except BaseException as error:
            _close_resources(channel, child)
            self._registry.logout(ticket)
            if isinstance(error, LaunchRefused):
                raise self._fail(
                    "launch",
                    "launch",
                    detail=error.reason,
                    exception="LaunchRefused",
                ) from None
            if isinstance(error, RpcRefused):
                raise self._fail(
                    "rpc",
                    "revoked" if error.reason == "session" else "protocol",
                    detail=error.reason,
                    exception="RpcRefused",
                ) from None
            self._record("error", stage, "unexpected", exception=type(error).__name__)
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
            raise self._fail("check", "closed", detail="not_open")
        if not _poll_open(child):
            self._release()
            raise self._fail("check", "channel", detail="child_exited")
        try:
            grants = self._registry.authorize(
                ticket, child=child.child_id, channel=child.channel_id
            )
        except SessionRefused as refused:
            self._release()
            raise self._fail(
                "check",
                _session_reason(refused.reason),
                detail=refused.reason,
                exception="SessionRefused",
            ) from None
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
            raise self._fail("close", "closed", detail="not_open")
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

    def _fail(
        self,
        stage: OperatorStage,
        reason: OperatorSessionReason,
        *,
        detail: str | None = None,
        exception: str | None = None,
        retry_after_seconds: float | None = None,
    ) -> OperatorSessionRefused:
        refused = OperatorSessionRefused(
            reason,
            stage=stage,
            detail=detail,
            exception=exception,
            retry_after_seconds=retry_after_seconds,
        )
        self._record(
            "refused",
            refused.stage,
            refused.reason,
            detail=refused.detail,
            exception=refused.exception,
            retry_after_seconds=refused.retry_after_seconds,
        )
        return refused

    def _record(
        self,
        event: Literal["refused", "error"],
        stage: OperatorStage,
        reason: str,
        *,
        detail: str | None = None,
        exception: str | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        sink = self._diagnostics
        if sink is None:
            return
        diagnostic = _diagnostic_event(
            event,
            stage,
            reason,
            detail=detail,
            exception=exception,
            retry_after_seconds=retry_after_seconds,
        )
        try:
            sink.record(diagnostic)
        except Exception:
            return

    def _require_terminal(self) -> None:
        try:
            trusted = self._console.trusted
        except (AttributeError, OSError, ValueError):
            trusted = False
        if trusted is not True:
            raise self._fail("terminal", "terminal", detail="not_trusted")

    def _read_secret(self) -> str:
        try:
            secret = self._console.read_secret("Passphrase: ")
        except (EOFError, OSError, OperatorPrerequisiteError) as error:
            raise self._fail(
                "secret",
                "terminal",
                detail="input_ended",
                exception=type(error).__name__,
            ) from None
        if not secret:
            raise self._fail("secret", "credentials", detail="empty")
        return secret

    def _login_identity(self, login_name: str, secret: str) -> LoginIdentity:
        try:
            return self._login.login(login_name, secret)
        except LoginRefused as refused:
            raise self._fail(
                "login",
                "authority" if refused.reason == "unavailable" else "credentials",
                detail=refused.reason,
                exception="LoginRefused",
                retry_after_seconds=(
                    refused.retry_after_seconds if refused.reason == "throttled" else None
                ),
            ) from None
        except LoginError as error:
            raise self._fail(
                "login",
                "authority",
                detail="error",
                exception=type(error).__name__,
            ) from None
        except (AuthorityStoreError, sqlite3.Error) as error:
            raise self._fail(
                "login",
                "authority",
                detail="error",
                exception=type(error).__name__,
            ) from None

    def _require_membership(self, identity: LoginIdentity, tenant: str) -> ActiveAuthority:
        try:
            live = self._authority.authority_for(identity.account_id, tenant)
        except (AuthorityStoreError, sqlite3.Error) as error:
            raise self._fail(
                "membership",
                "authority",
                detail="error",
                exception=type(error).__name__,
            ) from None
        if live is None:
            raise self._fail("membership", "membership", detail="missing")
        if live.account.status != "active":
            raise self._fail("membership", "membership", detail="account_inactive")
        if live.account.credential_epoch != identity.credential_epoch:
            raise self._fail("membership", "membership", detail="epoch_mismatch")
        if live.tenant.status != "active":
            raise self._fail("membership", "membership", detail="tenant_inactive")
        if live.membership.status != "active":
            raise self._fail("membership", "membership", detail="membership_inactive")
        return live


def _poll_open(child: OmpChild) -> bool:
    try:
        return child.process.poll() is None
    except (OSError, ValueError):
        return False


__all__ = [
    "OPERATOR_TOOL_NAME",
    "OperatorDiagnostic",
    "OperatorDiagnosticError",
    "OperatorDiagnosticLog",
    "OperatorDiagnosticSink",
    "OperatorSession",
    "OperatorSessionError",
    "OperatorSessionReason",
    "OperatorSessionReceipt",
    "OperatorSessionRefused",
    "OperatorSessionRequest",
    "OperatorSessionStatus",
    "OperatorStage",
]
