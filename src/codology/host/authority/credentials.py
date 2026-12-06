"""Credential state transitions applied inside an authority transaction.

These functions receive the open write transaction owned by
:class:`codology.host.authority.store.AuthorityStore`, change one account's credential
state and return the audit detail. They never return, log or serialize a stored
hash, and they never read a plaintext credential. The caller supplies the actor
and owns the audit row and commit.
"""

from __future__ import annotations

import json
import sqlite3

from codology.host.authority.records import now_iso
from codology.host.authority.schema import (
    AuthorityNotFound,
    CredentialConflict,
    CredentialStateConflict,
)


def apply_reset(
    connection: sqlite3.Connection,
    *,
    account_id: str,
    credential_hash: str,
    expected_epoch: int | None,
) -> str:
    """Replace an active account credential and move its epoch forward."""
    row = connection.execute(
        "SELECT status, credential_epoch FROM account WHERE account_id = ?",
        (account_id,),
    ).fetchone()
    if row is None:
        raise AuthorityNotFound(f"no account {account_id!r}.")
    prior = int(row["credential_epoch"])
    if row["status"] != "active":
        raise CredentialStateConflict(
            "a disabled account needs an explicit credential recovery, not a reset."
        )
    if expected_epoch is not None and prior != expected_epoch:
        raise CredentialConflict(f"credential epoch changed for {account_id!r}.")
    connection.execute(
        "UPDATE account SET credential_hash = ?, credential_epoch = ?, updated_at = ? "
        "WHERE account_id = ? AND credential_epoch = ? AND status = 'active'",
        (credential_hash, prior + 1, now_iso(), account_id, prior),
    )
    return json.dumps(
        {
            "account_id": account_id,
            "credential_epoch": prior + 1,
            "prior_epoch": prior,
            "status": "active",
        },
        sort_keys=True,
    )


def apply_retire(
    connection: sqlite3.Connection,
    *,
    account_id: str,
    expected_epoch: int | None,
    minimum_epoch: int | None,
    reason: str,
) -> str:
    """Disable an account, erase its hash and move the epoch at least to the floor."""
    row = connection.execute(
        "SELECT credential_epoch, credential_hash FROM account WHERE account_id = ?",
        (account_id,),
    ).fetchone()
    if row is None:
        raise AuthorityNotFound(f"no account {account_id!r}.")
    prior = int(row["credential_epoch"])
    if expected_epoch is not None and prior != expected_epoch:
        raise CredentialConflict(f"credential epoch changed for {account_id!r}.")
    resulting = prior + 1
    if minimum_epoch is not None and resulting < minimum_epoch:
        resulting = minimum_epoch
    connection.execute(
        "UPDATE account SET status = 'disabled', credential_hash = NULL, "
        "credential_epoch = ?, updated_at = ? WHERE account_id = ?",
        (resulting, now_iso(), account_id),
    )
    return json.dumps(
        {
            "account_id": account_id,
            "credential_epoch": resulting,
            "had_credential": row["credential_hash"] is not None,
            "prior_epoch": prior,
            "reason": reason,
            "status": "disabled",
        },
        sort_keys=True,
    )


def apply_recover(
    connection: sqlite3.Connection,
    *,
    account_id: str,
    credential_hash: str,
    expected_epoch: int | None,
) -> str:
    """Install a fresh credential and re-enable a disabled account."""
    row = connection.execute(
        "SELECT status, credential_epoch FROM account WHERE account_id = ?",
        (account_id,),
    ).fetchone()
    if row is None:
        raise AuthorityNotFound(f"no account {account_id!r}.")
    prior = int(row["credential_epoch"])
    if row["status"] != "disabled":
        raise CredentialStateConflict(
            "the account is already active; reset the credential instead."
        )
    if expected_epoch is not None and prior != expected_epoch:
        raise CredentialConflict(f"credential epoch changed for {account_id!r}.")
    connection.execute(
        "UPDATE account SET status = 'active', credential_hash = ?, "
        "credential_epoch = ?, updated_at = ? "
        "WHERE account_id = ? AND credential_epoch = ? AND status = 'disabled'",
        (credential_hash, prior + 1, now_iso(), account_id, prior),
    )
    return json.dumps(
        {
            "account_id": account_id,
            "credential_epoch": prior + 1,
            "prior_epoch": prior,
            "status": "active",
        },
        sort_keys=True,
    )


__all__ = ["apply_recover", "apply_reset", "apply_retire"]
