"""Send committed purchase-order submissions to the purchasing receiver.

This host-side connector implements the relay's ``LocalReceiver`` seam over
HTTP: it posts one committed outbox document verbatim to the configured
receiver endpoint and turns the receiver's durable receipt into the relay's
``Receipt``. It lives outside the portable core and uses only the standard
library, so importing the core never pulls in a purchasing SDK or transport.

Configuration comes from the host process only: ``REPL_LAB_PURCHASING_URL``
(base URL of the receiver) and ``REPL_LAB_PURCHASING_TOKEN`` (bearer token
for the lab account) in the environment. A missing value refuses
construction instead of falling back to any default endpoint or credential.

Receipt validation and status mapping follow the purchasing profile:

- A 2xx response is trusted only when its ``delivery_key`` equals the
  message dedup ID, ``remote_order_id`` and ``receipt_id`` are non-empty,
  ``replayed`` is a boolean, and ``payload_hash`` equals the SHA-256 of the
  canonical document that was sent. A mismatched delivery key raises
  ``InvalidOutboxMessage`` (the relay records no attempt and the effect
  stays pending); any other malformed or hash-mismatched receipt raises
  ``TransientDelivery`` so the same document is resent unchanged.
- 409 (same delivery key, different payload) and the other client-error
  rejections 400/401/403/404/422 raise ``PermanentDelivery``; the relay
  records ``FAILED`` and never borrows an earlier receipt.
- 5xx responses, timeouts, refused or dropped connections and unreadable
  responses raise ``TransientDelivery``; the relay records
  ``PENDING_RETRY`` and a later pass resends the same key and document.
- ``lookup`` reconciles one committed document by its delivery key without
  sending anything: a found order validated against the document returns
  its receipt, an absent order returns ``None``, and the same status
  mapping as the submit path applies otherwise. A lookup never marks an
  effect delivered by itself; the local receipt is recorded only when a
  relay pass resends the unchanged document and validates the reply.
- ``classify_remote`` turns that lookup into an explicit remote
  disposition — confirmed present, confirmed absent, unknown, receipt
  mismatch or refused — so an inconclusive outcome is never silently
  treated as delivered. A receipt whose contents cannot be validated
  raises ``ReceiptMismatch`` (a ``TransientDelivery`` subclass) instead of
  a plain transient failure, keeping "the receiver answered with an
  unusable receipt" distinct from "the receiver could not be asked".
- ``reconcile_committed_purchases`` is the relay pass to use after an
  inconclusive send: it classifies first and resends the unchanged
  document only when the lookup verified the retry is safe (confirmed
  absent, or confirmed present so the resend is a replay of the same
  remote order). Unknown, mismatch and refused outcomes hold or fail the
  intent beside its committed row without sending anything, so a later
  authorized pass can reconcile again once the receiver answers clearly.

The connector never invents a receipt: ``DELIVERED`` exists only after the
relay records the validated receipt this connector returns.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast
from urllib.parse import quote, urlsplit

from codology.actions.relay import (
    Delivery,
    DeliveryStatus,
    InvalidOutboxMessage,
    OutboxMessage,
    PermanentDelivery,
    Receipt,
    TransientDelivery,
    deliver_committed,
)
from codology.adapters.sqlite.relay import SQLiteRelayStore, create_relay_schema

PURCHASING_URL_ENV = "REPL_LAB_PURCHASING_URL"
PURCHASING_TOKEN_ENV = "REPL_LAB_PURCHASING_TOKEN"
_SUBMIT_PATH = "/v1/purchase-orders"
_PERMANENT_STATUSES = frozenset({400, 401, 403, 404, 409, 422})
_SUCCESS_STATUSES = frozenset({200, 201})


class ConnectorConfigError(ValueError):
    """The host supplied no usable purchasing receiver configuration."""


class ReceiptMismatch(TransientDelivery):
    """The receiver answered, but its receipt cannot be validated.

    Distinct from a plain ``TransientDelivery`` (the receiver could not be
    reached or answered with a retryable status): a mismatch means a
    receipt was presented and failed validation, so the remote outcome
    must be reconciled rather than blindly resent.
    """


RemoteState = Literal["CONFIRMED", "ABSENT", "UNKNOWN", "RECEIPT_MISMATCH", "REFUSED"]


@dataclass(frozen=True, slots=True)
class RemoteObservation:
    """What one lookup by delivery key establishes about the remote order.

    ``CONFIRMED`` means the receiver holds this exact delivery key with a
    receipt validated against the committed document, and ``receipt``
    carries that stored receipt. ``ABSENT`` means the receiver confirmed
    nothing is stored under the key. ``UNKNOWN`` means the receiver could
    not be asked (transport failure or a retryable status).
    ``RECEIPT_MISMATCH`` means a receipt was presented but failed
    validation. ``REFUSED`` means the receiver permanently refused the
    lookup. Only ``CONFIRMED`` and ``ABSENT`` verify that resending the
    unchanged document is safe.
    """

    state: RemoteState
    dedup_id: str
    detail: str
    receipt: Receipt | None = None


def _canonical(document: Mapping[str, object]) -> bytes:
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def _receipt_text(parsed: dict[str, object], field: str) -> str:
    value = parsed.get(field)
    if isinstance(value, str) and value.strip():
        return value
    raise ReceiptMismatch(f"the purchasing receipt has no usable {field}.")


class PurchasingConnector:
    """A ``LocalReceiver`` that submits committed documents over HTTP."""

    def __init__(self, base_url: str, token: str, *, timeout: float = 10.0) -> None:
        if not token.strip():
            raise ConnectorConfigError(
                "a purchasing receiver token is required; refusing to send without one."
            )
        if not math.isfinite(timeout) or timeout <= 0:
            raise ConnectorConfigError("timeout must be a positive number of seconds.")
        if not base_url.strip():
            raise ConnectorConfigError(
                "a purchasing receiver base URL is required; refusing to send without one."
            )
        try:
            parts = urlsplit(base_url.strip())
            port = parts.port
        except ValueError as exc:
            raise ConnectorConfigError(
                f"the purchasing receiver base URL is invalid: {exc}"
            ) from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ConnectorConfigError(
                "the purchasing receiver base URL must name an http(s) host."
            )
        if parts.query or parts.fragment or parts.username or parts.password:
            raise ConnectorConfigError(
                "the purchasing receiver base URL must not carry credentials, "
                "a query or a fragment."
            )
        self._scheme = parts.scheme
        self._host = parts.hostname
        self._port = port
        self._prefix = parts.path.rstrip("/")
        self._token = token.strip()
        self._timeout = float(timeout)

    @classmethod
    def from_env(
        cls,
        *,
        timeout: float = 10.0,
        environ: Mapping[str, str] | None = None,
    ) -> PurchasingConnector:
        """Build the connector from the host environment, refusing gaps loudly."""
        env = os.environ if environ is None else environ
        base_url = env.get(PURCHASING_URL_ENV, "")
        token = env.get(PURCHASING_TOKEN_ENV, "")
        missing = [
            name
            for name, value in (
                (PURCHASING_URL_ENV, base_url),
                (PURCHASING_TOKEN_ENV, token),
            )
            if not value.strip()
        ]
        if missing:
            raise ConnectorConfigError(
                "purchasing receiver configuration is incomplete; set "
                + " and ".join(missing)
                + " in the host environment."
            )
        return cls(base_url, token, timeout=timeout)

    def _exchange(
        self, method: str, path: str, *, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        """Run one HTTP round trip; transport failures are transient."""
        connection: http.client.HTTPConnection
        if self._scheme == "https":
            connection = http.client.HTTPSConnection(self._host, self._port, timeout=self._timeout)
        else:
            connection = http.client.HTTPConnection(self._host, self._port, timeout=self._timeout)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read()
        except (OSError, http.client.HTTPException) as exc:
            raise TransientDelivery(
                f"the purchasing receiver could not be reached ({type(exc).__name__})."
            ) from exc
        finally:
            connection.close()

    def receive(self, message: OutboxMessage) -> Receipt:
        """POST the committed document unchanged and validate its receipt."""
        body = _canonical(message.document)
        expected_hash = "sha256:" + hashlib.sha256(body).hexdigest()
        status, raw = self._exchange(
            "POST",
            f"{self._prefix}{_SUBMIT_PATH}",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": message.dedup_id,
                "Authorization": f"Bearer {self._token}",
            },
        )
        if status in _SUCCESS_STATUSES:
            return self._validated_receipt(message, raw, expected_hash)
        if status in _PERMANENT_STATUSES or 400 <= status < 500:
            raise PermanentDelivery(
                f"the purchasing receiver rejected the submission with status {status}."
            )
        raise TransientDelivery(
            f"the purchasing receiver answered with status {status}; the send can be retried."
        )

    def lookup(self, message: OutboxMessage) -> Receipt | None:
        """Reconcile by delivery key without sending; ``None`` means absent."""
        expected_hash = "sha256:" + hashlib.sha256(_canonical(message.document)).hexdigest()
        path = f"{self._prefix}{_SUBMIT_PATH}/by-delivery-key/{quote(message.dedup_id, safe='')}"
        status, raw = self._exchange(
            "GET", path, body=None, headers={"Authorization": f"Bearer {self._token}"}
        )
        if status == 404:
            return None
        if status in _SUCCESS_STATUSES:
            return self._validated_receipt(message, raw, expected_hash)
        if status in _PERMANENT_STATUSES or 400 <= status < 500:
            raise PermanentDelivery(
                f"the purchasing receiver refused the lookup with status {status}."
            )
        raise TransientDelivery(
            f"the purchasing receiver answered the lookup with status {status}; "
            "the send can be retried unchanged."
        )

    def classify_remote(self, message: OutboxMessage) -> RemoteObservation:
        """Classify the remote outcome for one committed document by lookup.

        Sends nothing. A validated stored receipt is ``CONFIRMED`` (with
        that receipt), a confirmed absence is ``ABSENT``, an unusable or
        foreign receipt is ``RECEIPT_MISMATCH``, a permanent refusal is
        ``REFUSED`` and anything that leaves the outcome unobserved — the
        receiver unreachable, a retryable status, a dropped reply — is
        ``UNKNOWN``, never a guess in either direction.
        """
        try:
            receipt = self.lookup(message)
        except (ReceiptMismatch, InvalidOutboxMessage) as exc:
            return RemoteObservation(
                "RECEIPT_MISMATCH", message.dedup_id, str(exc) or "the receipt is unusable."
            )
        except PermanentDelivery as exc:
            return RemoteObservation(
                "REFUSED", message.dedup_id, str(exc) or "the receiver refused the lookup."
            )
        except TransientDelivery as exc:
            return RemoteObservation(
                "UNKNOWN",
                message.dedup_id,
                str(exc) or "the receiver could not be asked about this delivery key.",
            )
        if receipt is None:
            return RemoteObservation(
                "ABSENT",
                message.dedup_id,
                "the receiver holds no order under this delivery key.",
            )
        return RemoteObservation(
            "CONFIRMED",
            message.dedup_id,
            "the receiver holds this delivery key with a validated receipt.",
            receipt,
        )

    @staticmethod
    def _validated_receipt(message: OutboxMessage, raw: bytes, expected_hash: str) -> Receipt:
        try:
            parsed: object = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ReceiptMismatch("the purchasing receipt is not readable JSON.") from exc
        if not isinstance(parsed, dict):
            raise ReceiptMismatch("the purchasing receipt is not a JSON object.")
        receipt = cast("dict[str, object]", parsed)
        delivery_key = receipt.get("delivery_key")
        if (
            isinstance(delivery_key, str)
            and delivery_key.strip()
            and delivery_key != message.dedup_id
        ):
            raise InvalidOutboxMessage("the purchasing receipt acknowledges a different dedup ID.")
        if not isinstance(delivery_key, str) or not delivery_key.strip():
            raise ReceiptMismatch("the purchasing receipt has no usable delivery_key.")
        receipt_id = _receipt_text(receipt, "receipt_id")
        _receipt_text(receipt, "remote_order_id")
        replayed = receipt.get("replayed")
        if type(replayed) is not bool:
            raise ReceiptMismatch("the purchasing receipt has no boolean replayed flag.")
        payload_hash = receipt.get("payload_hash")
        if not isinstance(payload_hash, str) or not payload_hash.strip():
            raise ReceiptMismatch("the purchasing receipt has no usable payload_hash.")
        if payload_hash != expected_hash:
            raise ReceiptMismatch("the purchasing receipt hash does not match the sent document.")
        return Receipt(message.dedup_id, receipt_id, replayed)


def relay_committed_purchases(
    database: str | Path,
    connector: PurchasingConnector | None = None,
    *,
    limit: int = 20,
) -> tuple[Delivery, ...]:
    """Run one relay pass over a local store through the purchasing connector.

    The relay reads only committed intents from the store bound to
    ``database`` and records each outcome beside them; a pass with no
    connector builds one from the host environment and refuses when that
    configuration is incomplete instead of delivering anywhere else.
    """
    resolved = connector if connector is not None else PurchasingConnector.from_env()
    path = Path(database)
    create_relay_schema(path)
    return deliver_committed(SQLiteRelayStore(path), resolved, limit=limit)


def reconcile_committed_purchases(
    database: str | Path,
    connector: PurchasingConnector | None = None,
    *,
    limit: int = 20,
) -> tuple[Delivery, ...]:
    """Relay pass that reconciles before resending; never sends blind.

    For each committed intent the pass first classifies the remote
    outcome by delivery key. Only a verified outcome resends the
    unchanged document: ``ABSENT`` (the retry's first send) or
    ``CONFIRMED`` (a replay against the same stored remote order, whose
    receipt must again validate and name the observed receipt before
    anything is recorded delivered). ``UNKNOWN`` and ``RECEIPT_MISMATCH``
    hold the intent as pending-retry beside its committed row with the
    classification in the recorded detail — not delivered, not failed,
    not resent — and ``REFUSED`` records the intent permanently failed
    with the refusal in its detail. Held intents stay in the committed
    outbox for a later authorized pass once the receiver answers clearly;
    no new delivery key is ever minted here.
    """
    resolved = connector if connector is not None else PurchasingConnector.from_env()
    path = Path(database)
    create_relay_schema(path)
    store = SQLiteRelayStore(path)
    deliveries: list[Delivery] = []
    for message in store.committed_messages(limit):
        observation = resolved.classify_remote(message)
        if observation.state in {"UNKNOWN", "RECEIPT_MISMATCH"}:
            label = "unknown" if observation.state == "UNKNOWN" else "receipt mismatch"
            detail = f"remote {label}; delivery held, not resent: {observation.detail}"
            recorded = store.record_attempt(message, "PENDING_RETRY", detail)
            deliveries.append(
                Delivery(
                    message.id,
                    message.dedup_id,
                    "PENDING_RETRY",
                    recorded=recorded,
                    detail=detail,
                )
            )
            continue
        if observation.state == "REFUSED":
            detail = f"remote lookup refused: {observation.detail}"
            recorded = store.record_attempt(message, "FAILED", detail)
            deliveries.append(
                Delivery(message.id, message.dedup_id, "FAILED", recorded=recorded, detail=detail)
            )
            continue
        try:
            receipt = resolved.receive(message)
            if receipt.dedup_id != message.dedup_id:
                raise InvalidOutboxMessage("the receiver acknowledged a different dedup ID.")
            if (
                observation.state == "CONFIRMED"
                and observation.receipt is not None
                and receipt.notification_id != observation.receipt.notification_id
            ):
                raise ReceiptMismatch(
                    "the replayed receipt does not name the observed remote order."
                )
            status: DeliveryStatus = "DELIVERED"
            detail = receipt.notification_id
            replayed = receipt.replayed
        except InvalidOutboxMessage as exc:
            status = "PENDING_RETRY"
            detail = f"remote receipt mismatch; delivery held, not resent: {exc}"
            replayed = False
        except PermanentDelivery as exc:
            status = "FAILED"
            detail = str(exc) or "the receiver rejected the notification permanently."
            replayed = False
        except TransientDelivery as exc:
            label = "receipt mismatch" if isinstance(exc, ReceiptMismatch) else "unknown"
            status = "PENDING_RETRY"
            detail = f"remote {label}; delivery held: {exc}"
            replayed = False
        recorded = store.record_attempt(message, status, detail)
        deliveries.append(
            Delivery(
                message.id,
                message.dedup_id,
                status,
                replayed=replayed,
                recorded=recorded,
                detail=detail,
            )
        )
    return tuple(deliveries)


__all__ = [
    "PURCHASING_TOKEN_ENV",
    "PURCHASING_URL_ENV",
    "ConnectorConfigError",
    "PurchasingConnector",
    "ReceiptMismatch",
    "RemoteObservation",
    "RemoteState",
    "reconcile_committed_purchases",
    "relay_committed_purchases",
]
