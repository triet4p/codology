"""Lab host enrollment and authenticated locator delivery.

This host-owned boundary authenticates stable issuer and resolver enrollments
before forwarding an opaque locator to the resolver's business callback. It is
an integration primitive for the lab, not production IAM or a network protocol.
"""

from __future__ import annotations

import hashlib
import math
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast, final

EnrollmentRole = Literal["issuer", "resolver"]
TrustReason = Literal[
    "credential",
    "enrollment",
    "expired",
    "revoked",
    "issuer",
    "audience",
    "namespace",
    "unavailable",
]


class ResolverTrustRefused(Exception):
    """Uniform delivery refusal; the reason is reserved for protected host audit."""

    def __init__(self, reason: TrustReason) -> None:
        super().__init__("locator delivery refused")
        self.reason = reason


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 256:
        raise ValueError("invalid host identifier")
    if value.strip() != value or any(ord(character) < 32 for character in value):
        raise ValueError("invalid host identifier")
    return value


def _credential_digest(credential: object) -> bytes:
    try:
        return hashlib.sha256(cast(str, credential).encode("utf-8", errors="strict")).digest()
    except UnicodeEncodeError:
        raise ValueError("invalid host credential") from None


def _expiry(value: object) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError("invalid enrollment expiry")
    expiry = float(value)
    if not math.isfinite(expiry) or expiry <= 0:
        raise ValueError("invalid enrollment expiry")
    return expiry


@dataclass(frozen=True, slots=True)
class _Enrollment:
    host_id: str
    role: EnrollmentRole
    namespace: str
    audience: str
    credential_hash: bytes
    expires_at: float
    revoked: bool


@final
class ResolverTrustStore:
    """Separate host-owned SQLite enrollment registry for the lab profile."""

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)

    def initialize(self) -> None:
        try:
            with sqlite3.connect(self._path) as connection:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS host_enrollment ("
                    "host_id TEXT PRIMARY KEY, "
                    "role TEXT NOT NULL CHECK(role IN ('issuer','resolver')), "
                    "namespace TEXT NOT NULL, audience TEXT NOT NULL, "
                    "credential_hash BLOB NOT NULL UNIQUE, expires_at REAL NOT NULL, "
                    "revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1)))"
                )
                connection.execute("PRAGMA user_version = 1")
        except sqlite3.Error:
            raise ResolverTrustRefused("unavailable") from None

    def enroll(
        self,
        *,
        host_id: str,
        role: EnrollmentRole,
        namespace: str,
        audience: str,
        credential: str,
        expires_at: float,
    ) -> None:
        host_id = _identifier(host_id)
        namespace = _identifier(namespace)
        audience = _identifier(audience)
        if role not in ("issuer", "resolver"):
            raise ValueError("invalid enrollment role")
        digest = _credential_digest(credential)
        expiry = _expiry(expires_at)
        try:
            with sqlite3.connect(self._path) as connection:
                connection.execute(
                    "INSERT INTO host_enrollment "
                    "(host_id, role, namespace, audience, credential_hash, expires_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (host_id, role, namespace, audience, digest, expiry),
                )
        except sqlite3.IntegrityError:
            raise ValueError("host is already enrolled") from None
        except sqlite3.Error:
            raise ResolverTrustRefused("unavailable") from None

    def revoke(self, host_id: str) -> None:
        host_id = _identifier(host_id)
        try:
            with sqlite3.connect(self._path) as connection:
                cursor = connection.execute(
                    "UPDATE host_enrollment SET revoked = 1 WHERE host_id = ?", (host_id,)
                )
                if cursor.rowcount != 1:
                    raise ValueError("host is not enrolled")
        except sqlite3.Error:
            raise ResolverTrustRefused("unavailable") from None

    def _enrollment(self, credential: str) -> _Enrollment:
        try:
            digest = _credential_digest(credential)
        except ValueError:
            raise ResolverTrustRefused("credential") from None
        try:
            with sqlite3.connect(self._path) as connection:
                row = connection.execute(
                    "SELECT host_id, role, namespace, audience, credential_hash, "
                    "expires_at, revoked FROM host_enrollment WHERE credential_hash = ?",
                    (digest,),
                ).fetchone()
        except sqlite3.Error:
            raise ResolverTrustRefused("unavailable") from None
        if row is None:
            raise ResolverTrustRefused("credential")
        host_id, role, namespace, audience, stored_hash, expires_at, revoked = row
        if role not in ("issuer", "resolver") or not isinstance(stored_hash, bytes):
            raise ResolverTrustRefused("enrollment")
        return _Enrollment(
            str(host_id),
            role,  # type: ignore[arg-type]
            str(namespace),
            str(audience),
            stored_hash,
            float(expires_at),
            bool(revoked),
        )

    def enrollment(self, credential: str) -> _Enrollment:
        """Resolve one enrollment by credential for the paired resolver endpoint."""
        return self._enrollment(credential)

    def issuer_configuration(
        self, credential: str, *, namespace: str, now: float
    ) -> tuple[str, str]:
        """Return stable issuer identity and configured audience after live trust checks."""
        enrollment = self._enrollment(credential)
        if enrollment.role != "issuer":
            raise ResolverTrustRefused("issuer")
        if enrollment.revoked:
            raise ResolverTrustRefused("revoked")
        if not math.isfinite(now) or now >= enrollment.expires_at:
            raise ResolverTrustRefused("expired")
        if enrollment.namespace != _identifier(namespace):
            raise ResolverTrustRefused("namespace")
        return enrollment.host_id, enrollment.audience

    def resolver_configuration(
        self, credential: str, *, host_id: str, namespace: str, now: float
    ) -> str:
        """Return the configured resolver audience after live trust checks."""
        enrollment = self._enrollment(credential)
        if enrollment.role != "resolver":
            raise ResolverTrustRefused("enrollment")
        if enrollment.host_id != _identifier(host_id):
            raise ResolverTrustRefused("enrollment")
        if enrollment.revoked:
            raise ResolverTrustRefused("revoked")
        if not math.isfinite(now) or now >= enrollment.expires_at:
            raise ResolverTrustRefused("expired")
        if enrollment.namespace != _identifier(namespace):
            raise ResolverTrustRefused("namespace")
        if enrollment.audience != enrollment.host_id:
            raise ResolverTrustRefused("audience")
        return enrollment.audience

    def issuer_enrolled(self, issuer_id: str, *, namespace: str, audience: str, now: float) -> None:
        """Verify a stored issuer identity is still a live configured issuer."""
        issuer_id = _identifier(issuer_id)
        namespace = _identifier(namespace)
        audience = _identifier(audience)
        try:
            with sqlite3.connect(self._path) as connection:
                row = connection.execute(
                    "SELECT role, namespace, audience, expires_at, revoked "
                    "FROM host_enrollment WHERE host_id = ?",
                    (issuer_id,),
                ).fetchone()
        except sqlite3.Error:
            raise ResolverTrustRefused("unavailable") from None
        if row is None:
            raise ResolverTrustRefused("enrollment")
        role, stored_namespace, stored_audience, expires_at, revoked = row
        if role != "issuer":
            raise ResolverTrustRefused("issuer")
        if bool(revoked):
            raise ResolverTrustRefused("revoked")
        if not math.isfinite(now) or now >= float(expires_at):
            raise ResolverTrustRefused("expired")
        if str(stored_namespace) != namespace or str(stored_audience) != audience:
            raise ResolverTrustRefused("audience")


@final
class HostResolverBoundary:
    """Configured resolver endpoint that authenticates both enrolled hosts."""

    def __init__(
        self,
        trust: ResolverTrustStore,
        *,
        host_id: str,
        namespace: str,
        credential: str,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._trust = trust
        self._host_id = _identifier(host_id)
        self._namespace = _identifier(namespace)
        self._credential = credential
        _credential_digest(credential)
        self._clock = clock

    def receive(
        self,
        locator: str,
        *,
        issuer_credential: str,
        resolve: Callable[[str], object],
    ) -> object:
        """Authenticate the configured endpoint and issuer before resolver work."""
        if not isinstance(cast(object, locator), str) or not locator or len(locator) > 512:
            raise ResolverTrustRefused("enrollment")
        if not callable(resolve):
            raise TypeError("resolve must be callable")
        now = self._clock()
        if not isinstance(cast(object, now), int | float) or not math.isfinite(now):
            raise ResolverTrustRefused("unavailable")
        local = self._trust.enrollment(self._credential)
        issuer = self._trust.enrollment(issuer_credential)
        for enrollment in (local, issuer):
            if enrollment.revoked:
                raise ResolverTrustRefused("revoked")
            if now >= enrollment.expires_at:
                raise ResolverTrustRefused("expired")
            if enrollment.namespace != self._namespace:
                raise ResolverTrustRefused("namespace")
        if local.host_id != self._host_id or local.role != "resolver":
            raise ResolverTrustRefused("enrollment")
        if local.audience != self._host_id:
            raise ResolverTrustRefused("audience")
        if issuer.role != "issuer":
            raise ResolverTrustRefused("issuer")
        if issuer.audience != self._host_id:
            raise ResolverTrustRefused("audience")
        return resolve(locator)


__all__ = ["HostResolverBoundary", "ResolverTrustRefused", "ResolverTrustStore"]
