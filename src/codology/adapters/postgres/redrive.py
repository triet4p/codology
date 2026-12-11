"""Host-authorized redrive controls for committed PostgreSQL relay effects.

This experimental surface never creates an outbox intent or invokes a handler.
A host supplies live authorization and a trusted receiver receipt verifier; a
redrive is permitted only after the verifier confirms that retrying the exact
stored intent is safe.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol, cast

from codology.actions.ledger import deserialize
from codology.adapters.postgres.relay import (
    APPLICATION_PREFIX,
    _connect,  # pyright: ignore[reportPrivateUsage]
    _Connection,  # pyright: ignore[reportPrivateUsage]
    _identifier,  # pyright: ignore[reportPrivateUsage]
    _qualified,  # pyright: ignore[reportPrivateUsage]
    _rollback,  # pyright: ignore[reportPrivateUsage]
)

ReceiptDecision = Literal["SAFE_TO_RETRY", "DELIVERED", "UNRESOLVED", "UNTRUSTED"]


class RedriveDenied(PermissionError):
    """The redrive preview or authorization failed closed."""


class RedriveAuthorizer(Protocol):
    """Host-owned live authorization check for effect redrive."""

    def authorize(self, actor: str, tenant: str, permission: str) -> bool:
        """Return whether the actor currently has the named tenant permission."""
        ...


class ReceiptVerifier(Protocol):
    """Trusted receiver-side lookup for the exact durable effect intent."""

    def verify(self, dedup_id: str, document: Mapping[str, object]) -> ReceiptDecision:
        """Classify the receipt for the exact stored intent document."""
        ...


@dataclass(frozen=True, slots=True)
class RedrivePreview:
    """Read-only view of the exact effect a caller proposes to redrive."""

    outbox_id: str
    tenant: str
    dedup_id: str
    payload: Mapping[str, object]
    status: Literal["FAILED"]
    attempts: int


@dataclass(frozen=True, slots=True)
class RedriveReceipt:
    """Durable result of one authorized redrive decision."""

    audit_id: str
    actor: str
    reason: str
    outbox_id: str
    tenant: str
    dedup_id: str
    attempts: int


class PostgresRedrive:
    """Preview and authorize a retry of one terminal committed effect."""

    def __init__(
        self,
        dsn: str,
        *,
        schema: str,
        authorizer: RedriveAuthorizer,
        receipt_verifier: ReceiptVerifier,
        outbox_table: str = "outbox",
        ledger_table: str = "request_ledger",
        claim_table: str = "relay_claim",
        attempt_table: str = "relay_attempt",
        audit_table: str = "relay_redrive_audit",
    ) -> None:
        if not dsn.strip():
            raise ValueError("dsn must be a non-empty connection string.")
        self._dsn = dsn
        self.schema = _identifier(schema, "schema")
        self._outbox = _qualified(self.schema, _identifier(outbox_table, "outbox_table"))
        self._ledger = _qualified(self.schema, _identifier(ledger_table, "ledger_table"))
        self._claims = _qualified(self.schema, _identifier(claim_table, "claim_table"))
        self._attempts = _qualified(self.schema, _identifier(attempt_table, "attempt_table"))
        self._audit = _qualified(self.schema, _identifier(audit_table, "audit_table"))
        self._authorizer = authorizer
        self._receipt_verifier = receipt_verifier

    def preview(self, actor: str, tenant: str, dedup_id: str) -> RedrivePreview:
        """Authorize and inspect a failed effect without changing durable state."""
        self._authorize(actor, tenant)
        connection = _connect(self._dsn, f"{APPLICATION_PREFIX}redrive-preview")
        try:
            return self._preview(connection, tenant, dedup_id)
        finally:
            connection.close()

    def authorize(
        self,
        actor: str,
        tenant: str,
        dedup_id: str,
        *,
        reason: str,
        request_id: str,
    ) -> RedriveReceipt:
        """Audit approval and requeue the same failed intent in one transaction."""
        actor = self._text(actor, "actor", 200)
        tenant = self._text(tenant, "tenant", 200)
        reason = self._text(reason, "reason", 1000)
        request_id = self._text(request_id, "request_id", 200)
        preflight = self.preview(actor, tenant, dedup_id)
        self._authorize(actor, tenant)
        connection = _connect(self._dsn, f"{APPLICATION_PREFIX}redrive-authorize")
        try:
            preview = self._preview(connection, tenant, dedup_id, lock=True, verify_receipt=False)
            if (
                preview.outbox_id != preflight.outbox_id
                or preview.tenant != preflight.tenant
                or preview.dedup_id != preflight.dedup_id
                or dict(preview.payload) != dict(preflight.payload)
                or preview.attempts != preflight.attempts
            ):
                raise RedriveDenied("effect state changed after preview.")
            inserted = connection.execute(
                f"INSERT INTO {self._audit} "
                "(audit_id, request_id, actor, tenant, reason, outbox_id, dedup_id, attempts) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (request_id) DO NOTHING RETURNING audit_id",
                (
                    request_id,
                    request_id,
                    actor,
                    tenant,
                    reason,
                    preview.outbox_id,
                    dedup_id,
                    preview.attempts,
                ),
            ).fetchone()
            if inserted is None:
                raise RedriveDenied("this redrive request was already used.")
            updated = connection.execute(
                f"UPDATE {self._outbox} SET status = 'PENDING_RETRY' "
                "WHERE id = %s AND dedup_id = %s AND tenant = %s AND status = 'FAILED'",
                (preview.outbox_id, dedup_id, tenant),
            )
            if updated.rowcount != 1:
                raise RedriveDenied("the effect is no longer eligible for redrive.")
            connection.commit()
            return RedriveReceipt(
                request_id,
                actor,
                reason,
                preview.outbox_id,
                tenant,
                dedup_id,
                preview.attempts,
            )
        except BaseException:
            _rollback(connection)
            raise
        finally:
            connection.close()

    def _authorize(self, actor: str, tenant: str) -> None:
        actor = self._text(actor, "actor", 200)
        tenant = self._text(tenant, "tenant", 200)
        try:
            allowed = self._authorizer.authorize(actor, tenant, "effect.redrive")
        except Exception as exc:
            raise RedriveDenied("redrive authority could not be verified.") from exc
        if allowed is not True:
            raise RedriveDenied("actor is not authorized to redrive effects.")

    def _preview(
        self,
        connection: _Connection,
        tenant: str,
        dedup_id: str,
        *,
        lock: bool = False,
        verify_receipt: bool = True,
    ) -> RedrivePreview:
        dedup_id = self._text(dedup_id, "dedup_id", 200)
        row = connection.execute(
            f"SELECT id, tenant, dedup_id, payload, status FROM {self._outbox} "
            "WHERE dedup_id = %s" + (" FOR UPDATE" if lock else ""),
            (dedup_id,),
        ).fetchone()
        if row is None:
            raise RedriveDenied("effect is not eligible for redrive.")
        outbox_id, row_tenant, stored_dedup = str(row[0]), str(row[1]), str(row[2])
        serialized, status = row[3], str(row[4])
        if row_tenant != tenant or stored_dedup != dedup_id:
            raise RedriveDenied("effect is not eligible for redrive.")
        if status != "FAILED":
            raise RedriveDenied("effect is not a failed effect.")
        document = deserialize(serialized) if isinstance(serialized, str) else None
        if (
            document is None
            or document.get("id") != outbox_id
            or document.get("dedup_id") != dedup_id
        ):
            raise RedriveDenied("effect payload is not a trusted relay intent.")
        execution_id = document.get("execution_id")
        if not isinstance(execution_id, str) or not execution_id.strip():
            raise RedriveDenied("effect payload is not a trusted relay intent.")
        committed = connection.execute(
            f"SELECT 1 FROM {self._ledger} WHERE execution_id = %s AND tenant = %s "
            "AND status = 'COMMITTED' LIMIT 1",
            (execution_id, tenant),
        ).fetchone()
        if committed is None:
            raise RedriveDenied("effect is not a failed effect for a committed execution.")
        payload = document.get("payload")
        if not isinstance(payload, Mapping):
            raise RedriveDenied("effect payload is not a trusted relay intent.")
        active = connection.execute(
            f"SELECT owner, expires_at FROM {self._claims} WHERE dedup_id = %s"
            + (" FOR UPDATE" if lock else ""),
            (dedup_id,),
        ).fetchone()
        if active is not None and active[0] is not None and active[1] is not None:
            held = connection.execute("SELECT %s::timestamptz > now()", (active[1],)).fetchone()
            if held is not None and bool(held[0]):
                raise RedriveDenied("effect is currently held by a relay worker.")
        if verify_receipt:
            connection.commit()
            try:
                decision = self._receipt_verifier.verify(dedup_id, document)
            except Exception as exc:
                raise RedriveDenied("receiver receipt could not be verified.") from exc
            if decision == "DELIVERED":
                raise RedriveDenied("effect is already delivered.")
            if decision != "SAFE_TO_RETRY":
                raise RedriveDenied("receiver receipt is unresolved or untrusted.")
        attempt = connection.execute(
            f"SELECT attempts FROM {self._attempts} WHERE dedup_id = %s",
            (dedup_id,),
        ).fetchone()
        attempts = 0 if attempt is None else int(cast(int, attempt[0]))
        return RedrivePreview(
            outbox_id, row_tenant, dedup_id, cast(Mapping[str, object], payload), "FAILED", attempts
        )

    @staticmethod
    def _text(value: object, name: str, limit: int) -> str:
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError(f"{name} must be non-empty text within {limit} characters.")
        if any(ord(character) < 32 for character in value):
            raise ValueError(f"{name} must not contain control characters.")
        return value


def create_redrive_schema(
    dsn: str,
    *,
    schema: str,
    audit_table: str = "relay_redrive_audit",
) -> None:
    """Install the host-owned durable redrive audit table in an existing schema."""
    qualified = _qualified(_identifier(schema, "schema"), _identifier(audit_table, "audit_table"))
    connection = _connect(dsn, f"{APPLICATION_PREFIX}redrive-bootstrap")
    try:
        connection.execute(
            f"CREATE TABLE IF NOT EXISTS {qualified} ("
            "audit_id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, "
            "actor TEXT NOT NULL, tenant TEXT NOT NULL, reason TEXT NOT NULL, "
            "outbox_id TEXT NOT NULL, dedup_id TEXT NOT NULL, attempts INTEGER NOT NULL, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        connection.commit()
    except BaseException:
        _rollback(connection)
        raise
    finally:
        connection.close()


__all__ = [
    "PostgresRedrive",
    "ReceiptDecision",
    "RedriveAuthorizer",
    "RedriveDenied",
    "RedrivePreview",
    "RedriveReceipt",
    "ReceiptVerifier",
    "create_redrive_schema",
]
