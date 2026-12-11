"""Operator-only credential reset, disable and recovery with restore detection.

This module owns the administrative path that replaces or retires a host
credential, re-enables a locked account with a fresh credential, and re-locks
accounts after an authority-store restore. It runs outside any agent channel:
the operator opens the trusted local console, asserts an audit label, confirms
the exact operation and, where a new credential is installed, types it twice
without echo. No old passphrase is requested or displayed, and no stored hash
is read into a receipt, log or error message.

Each credential change is planned in the operator recovery anchor, applied by
the authority store in one transaction with its administrative audit row, and
then confirmed in the anchor. A crash between those steps leaves an unfinished
recovery event that fails closed until the operator verifies the store. A
restored authority file older than the anchor is therefore visible rather than
silently reopening a credential; the operator re-locks every affected account
and reopens access only with a new credential.

The current host profile has exactly one host administrator: the account named
by the one-time bootstrap audit row. This path does not invent multi-admin
roles, a general policy engine or an OS identity check. The deployment owner
designates the operator and protects the authority store, the recovery anchor
and this console with OS access control. A process running as the same OS user
or SID is outside the guarantee, and neither this module nor the anchor claims
OS isolation.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast, final

from codology.host.authority.bootstrap import (
    BOOTSTRAP_ACTION,
    DEFAULT_PASSPHRASE_POLICY,
    OperatorConsole,
    PassphrasePolicy,
)
from codology.host.authority.login import (
    DEFAULT_PASSWORD_PROFILE,
    CredentialPolicyError,
    LoginUnavailableError,
)
from codology.host.authority.records import require_text
from codology.host.authority.recovery_anchor import RestoreAnchor
from codology.host.authority.recovery_records import RecoveryNotArmed, RestoreIssue, RestoreReport
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.store import Account, AuthorityStore

MAX_OPERATOR_LABEL_LENGTH = 128

ARM_CONFIRMATION = "ARM"
RESET_CONFIRMATION = "RESET"
DISABLE_CONFIRMATION = "DISABLE"
LOCKOUT_CONFIRMATION = "LOCKOUT"
RECOVER_CONFIRMATION = "RECOVER"
RESTORE_CONFIRMATION = "RESTORE"

RESET_ACTION = "credential.reset"
DISABLE_ACTION = "credential.retire"
RECOVER_ACTION = "credential.recover"

_REPAIRABLE_KINDS = frozenset(
    {"epoch_below_floor", "status_reopened", "missing_account", "unfinished_recovery"}
)


class RecoveryError(Exception):
    """Base error for the operator credential recovery path."""


class RecoveryPrerequisiteError(RecoveryError):
    """The console or recovery record does not satisfy an operator prerequisite."""


class RecoveryRefused(RecoveryError):
    """The operator input was refused before any authority change."""


@dataclass(frozen=True, slots=True)
class ArmRecoveryRequest:
    """Bind an operator recovery record to a bootstrapped authority store."""

    operator_label: str


@dataclass(frozen=True, slots=True)
class ResetCredentialRequest:
    """Replace the credential of one active account; the secret stays at the console."""

    account_id: str
    operator_label: str


@dataclass(frozen=True, slots=True)
class DisableCredentialRequest:
    """Retire the credential of one account without reading it."""

    account_id: str
    operator_label: str


@dataclass(frozen=True, slots=True)
class RecoverCredentialRequest:
    """Install a fresh credential and re-enable one locked account."""

    account_id: str
    operator_label: str


@dataclass(frozen=True, slots=True)
class RestoreCheckRequest:
    """Record an operator comparison of the store with the recovery anchor."""

    operator_label: str


@dataclass(frozen=True, slots=True)
class VerifyRestoreRequest:
    """Re-lock accounts that an older authority file brought back."""

    operator_label: str


@dataclass(frozen=True, slots=True)
class ArmReceipt:
    """Observable result of arming the recovery anchor; contains no secret."""

    anchor_path: str
    authority_admin: str
    accounts: int
    clean: bool


@dataclass(frozen=True, slots=True)
class CredentialReceipt:
    """Observable result of one credential change; contains no credential."""

    account_id: str
    action: str
    prior_epoch: int
    credential_epoch: int
    status: Literal["active", "disabled"]
    event_id: int
    last_admin_lockout: bool


@dataclass(frozen=True, slots=True)
class RestoreReceipt:
    """Observable result of an operator restore verification."""

    clean: bool
    revoked_accounts: tuple[str, ...]
    forgotten_accounts: tuple[str, ...]
    settled_events: int
    remaining_issues: tuple[RestoreIssue, ...]
    checked_at: str


def _checked_text(value: object, name: str, *, limit: int = 256) -> str:
    try:
        return require_text(value, name, limit=limit)
    except AuthorityStoreError as error:
        raise RecoveryRefused(str(error)) from None


def _checked_operator_label(value: object) -> str:
    label = _checked_text(value, "operator_label", limit=MAX_OPERATOR_LABEL_LENGTH)
    if label.casefold() in {"agent", "omp", "runtime", "session"}:
        raise RecoveryRefused(
            "operator_label must name the person at the console, not a runtime role."
        )
    return label


@final
class HostRecovery:
    """Operator credential recovery bound to one authority store and one anchor.

    The instance is created by the operator console or another explicitly
    trusted deployment entry point. No OMP tool, agent callback or business
    request is wired here, and every operation requires a trusted console.
    """

    def __init__(
        self,
        store_path: str | Path,
        anchor_path: str | Path,
        console: OperatorConsole,
        *,
        policy: PassphrasePolicy = DEFAULT_PASSPHRASE_POLICY,
    ) -> None:
        store_target = Path(store_path)
        anchor_target = Path(anchor_path)
        rendered_store = str(store_target)
        rendered_anchor = str(anchor_target)
        if not rendered_store or rendered_store == ":memory:" or rendered_store.startswith("file:"):
            raise RecoveryPrerequisiteError("host recovery requires a real authority file path.")
        if (
            not rendered_anchor
            or rendered_anchor == ":memory:"
            or rendered_anchor.startswith("file:")
        ):
            raise RecoveryPrerequisiteError("host recovery requires a real anchor file path.")
        if not store_target.parent.is_dir() or not anchor_target.parent.is_dir():
            raise RecoveryPrerequisiteError("host recovery parent directory does not exist.")
        if store_target.resolve() == anchor_target.resolve():
            raise RecoveryPrerequisiteError(
                "the authority store and the recovery anchor must be different files."
            )
        self._store = AuthorityStore(store_target)
        self._anchor = RestoreAnchor(anchor_target)
        self._console = console
        self._policy = policy

    @property
    def anchor_path(self) -> Path:
        return self._anchor.path

    @property
    def store_path(self) -> Path:
        return self._store.path

    def arm(self, request: ArmRecoveryRequest) -> ArmReceipt:
        """Create the recovery anchor once and record every current credential."""
        operator = _checked_operator_label(request.operator_label)
        self._require_console()
        administrator = self.bootstrap_administrator()
        self._confirm(
            ARM_CONFIRMATION,
            f"Type {ARM_CONFIRMATION} to create the operator recovery record {self._anchor.path}: ",
        )
        self._anchor.initialize(self._store, authority_admin=administrator, actor=operator)
        report = self._anchor.check(self._store)
        return ArmReceipt(
            anchor_path=str(self._anchor.path),
            authority_admin=administrator,
            accounts=len(self._store.accounts()),
            clean=report.clean,
        )

    def reset_credential(self, request: ResetCredentialRequest) -> CredentialReceipt:
        """Replace an active credential; the old passphrase is never requested."""
        operator = _checked_operator_label(request.operator_label)
        account_id = _checked_text(request.account_id, "account_id")
        self._require_console()
        account = self._require_account(account_id)
        self._require_armed()
        self._require_clean()
        if account.status != "active":
            raise RecoveryRefused(
                "the account is disabled; use the recover command with a fresh credential."
            )
        self._confirm(
            RESET_CONFIRMATION,
            f"Type {RESET_CONFIRMATION} to replace the credential for {account_id}: ",
        )
        passphrase = self._read_new_passphrase(account)
        credential_hash = self._hash_passphrase(passphrase)
        prior = account.credential_epoch
        event = self._anchor.plan(
            account_id,
            RESET_ACTION,
            prior_epoch=prior,
            planned_epoch=prior + 1,
            expected_active=True,
            actor=operator,
            detail=json.dumps({"login_name": account.login_name}, sort_keys=True),
        )
        try:
            updated = self._store.reset_credential(
                account_id,
                credential_hash,
                actor=operator,
                expected_epoch=prior,
            )
        except BaseException:
            self._abandon_quietly(event.event_id, operator, "authority store refused the reset")
            raise
        self._confirm_applied(event.event_id, updated.credential_epoch, operator)
        return CredentialReceipt(
            account_id=account_id,
            action=RESET_ACTION,
            prior_epoch=prior,
            credential_epoch=updated.credential_epoch,
            status="active",
            event_id=event.event_id,
            last_admin_lockout=False,
        )

    def disable_credential(self, request: DisableCredentialRequest) -> CredentialReceipt:
        """Retire a credential in one transaction and never read it first."""
        operator = _checked_operator_label(request.operator_label)
        account_id = _checked_text(request.account_id, "account_id")
        self._require_console()
        account = self._require_account(account_id)
        self._require_armed()
        self._require_clean()
        if account.status == "disabled" and account.credential_hash is None:
            raise RecoveryRefused("the account credential is already retired.")
        last_admin = self._is_last_active_administrator(account)
        phrase = LOCKOUT_CONFIRMATION if last_admin else DISABLE_CONFIRMATION
        self._confirm(
            phrase,
            f"Type {phrase} to retire the credential for {account_id}"
            + (" (no other active host administrator remains)" if last_admin else "")
            + ": ",
        )
        prior = account.credential_epoch
        event = self._anchor.plan(
            account_id,
            DISABLE_ACTION,
            prior_epoch=prior,
            planned_epoch=prior + 1,
            expected_active=False,
            actor=operator,
            detail=json.dumps({"login_name": account.login_name}, sort_keys=True),
        )
        try:
            updated = self._store.retire_credential(
                account_id,
                actor=operator,
                expected_epoch=prior,
                reason="operator-disable",
            )
        except BaseException:
            self._abandon_quietly(event.event_id, operator, "authority store refused the disable")
            raise
        self._confirm_applied(event.event_id, updated.credential_epoch, operator)
        return CredentialReceipt(
            account_id=account_id,
            action=DISABLE_ACTION,
            prior_epoch=prior,
            credential_epoch=updated.credential_epoch,
            status="disabled",
            event_id=event.event_id,
            last_admin_lockout=last_admin,
        )

    def recover_credential(self, request: RecoverCredentialRequest) -> CredentialReceipt:
        """Install a fresh credential and re-enable a locked account."""
        operator = _checked_operator_label(request.operator_label)
        account_id = _checked_text(request.account_id, "account_id")
        self._require_console()
        account = self._require_account(account_id)
        self._require_armed()
        self._require_clean()
        if account.status != "disabled":
            raise RecoveryRefused(
                "the account is active; use the reset command to replace its credential."
            )
        self._confirm(
            RECOVER_CONFIRMATION,
            f"Type {RECOVER_CONFIRMATION} to install a new credential and re-enable {account_id}: ",
        )
        passphrase = self._read_new_passphrase(account)
        credential_hash = self._hash_passphrase(passphrase)
        prior = account.credential_epoch
        event = self._anchor.plan(
            account_id,
            RECOVER_ACTION,
            prior_epoch=prior,
            planned_epoch=prior + 1,
            expected_active=True,
            actor=operator,
            detail=json.dumps({"login_name": account.login_name}, sort_keys=True),
        )
        try:
            updated = self._store.recover_credential(
                account_id,
                credential_hash,
                actor=operator,
                expected_epoch=prior,
            )
        except BaseException:
            self._abandon_quietly(event.event_id, operator, "authority store refused the recovery")
            raise
        self._confirm_applied(event.event_id, updated.credential_epoch, operator)
        return CredentialReceipt(
            account_id=account_id,
            action=RECOVER_ACTION,
            prior_epoch=prior,
            credential_epoch=updated.credential_epoch,
            status="active",
            event_id=event.event_id,
            last_admin_lockout=False,
        )

    def check_restore(self, request: RestoreCheckRequest) -> RestoreReport:
        """Compare the store with the anchor and record the operator's check."""
        operator = _checked_operator_label(request.operator_label)
        self._require_console()
        self._require_store()
        self._require_armed()
        report = self._anchor.check(self._store)
        self._anchor.record_check(
            operator,
            "clean" if report.clean else "issues",
            detail=json.dumps({"issues": len(report.issues)}, sort_keys=True),
        )
        return report

    def check_restore_state(self) -> RestoreReport:
        """Read-only comparison for a launcher preflight; writes no audit row."""
        self._require_store()
        self._require_armed()
        return self._anchor.check(self._store)

    def verify_restore(self, request: VerifyRestoreRequest) -> RestoreReceipt:
        """Re-lock every anchored account that the restored file brought back."""
        operator = _checked_operator_label(request.operator_label)
        self._require_console()
        self._require_store()
        self._require_armed()
        initial = self._anchor.check(self._store)
        if initial.clean:
            self._anchor.record_check(
                operator, "clean", detail=json.dumps({"reconciled": 0}, sort_keys=True)
            )
            return RestoreReceipt(
                clean=True,
                revoked_accounts=(),
                forgotten_accounts=(),
                settled_events=0,
                remaining_issues=(),
                checked_at=initial.checked_at,
            )
        repairable = [issue for issue in initial.issues if issue.kind in _REPAIRABLE_KINDS]
        self._confirm(
            RESTORE_CONFIRMATION,
            f"Type {RESTORE_CONFIRMATION} to re-lock {len(repairable)} account record(s) "
            f"that are older than {self._anchor.path}: ",
        )
        settled = self._settle_unfinished(initial.issues, operator)
        revoked: list[str] = []
        forgotten: list[str] = []
        for issue in self._anchor.check(self._store).issues:
            if issue.kind in ("epoch_below_floor", "status_reopened"):
                account = self._store.account(issue.account_id)
                if account is None:
                    continue
                floor = (
                    account.credential_epoch + 1 if issue.floor_epoch is None else issue.floor_epoch
                )
                updated = self._store.retire_credential(
                    issue.account_id,
                    actor=operator,
                    expected_epoch=account.credential_epoch,
                    minimum_epoch=floor,
                    reason="authority-restore",
                )
                self._anchor.record_revoke(
                    issue.account_id,
                    prior_epoch=account.credential_epoch,
                    observed_epoch=updated.credential_epoch,
                    actor=operator,
                    detail=json.dumps({"issue": issue.kind}, sort_keys=True),
                )
                revoked.append(issue.account_id)
            elif issue.kind == "missing_account":
                forgotten_now = self._anchor.forget_account(
                    issue.account_id,
                    actor=operator,
                    detail=json.dumps({"issue": issue.kind}, sort_keys=True),
                )
                if forgotten_now:
                    forgotten.append(issue.account_id)
        remaining = self._anchor.check(self._store)
        self._anchor.record_check(
            operator,
            "clean" if remaining.clean else "issues",
            detail=json.dumps(
                {
                    "forgotten": len(forgotten),
                    "remaining": len(remaining.issues),
                    "revoked": len(revoked),
                    "settled": settled,
                },
                sort_keys=True,
            ),
        )
        return RestoreReceipt(
            clean=remaining.clean,
            revoked_accounts=tuple(revoked),
            forgotten_accounts=tuple(forgotten),
            settled_events=settled,
            remaining_issues=remaining.issues,
            checked_at=remaining.checked_at,
        )

    def bootstrap_administrator(self) -> str:
        """Return the account named by the single bootstrap audit record."""
        self._require_store()
        entries = self._store.audit_entries_for_action(BOOTSTRAP_ACTION)
        if not entries:
            raise RecoveryRefused(
                "the authority store has no completed operator bootstrap; run it first."
            )
        if len(entries) != 1:
            raise RecoveryRefused("the authority store holds more than one bootstrap record.")
        try:
            parsed: object = json.loads(entries[0].detail)
        except (TypeError, ValueError):
            raise RecoveryRefused("the bootstrap audit record is not readable.") from None
        if not isinstance(parsed, dict):
            raise RecoveryRefused("the bootstrap audit record is not readable.")
        detail = cast(dict[str, object], parsed)
        administrator = detail.get("account_id")
        if not isinstance(administrator, str) or not administrator:
            raise RecoveryRefused("the bootstrap audit record names no administrator.")
        if self._store.account(administrator) is None:
            raise RecoveryRefused("the bootstrapped administrator is not in the authority store.")
        return administrator

    def _settle_unfinished(self, issues: Sequence[RestoreIssue], operator: str) -> int:
        settled = 0
        for issue in issues:
            if issue.kind != "unfinished_recovery" or issue.event_id is None:
                continue
            event = self._anchor.settle(issue.event_id, self._store, actor=operator)
            if event.state in ("applied", "abandoned"):
                settled += 1
        return settled

    def _require_console(self) -> None:
        try:
            trusted = self._console.trusted
        except (AttributeError, OSError, ValueError) as error:
            raise RecoveryPrerequisiteError(
                "operator console cannot be checked for trust."
            ) from error
        if trusted is not True:
            raise RecoveryPrerequisiteError(
                "operator console is not an interactive terminal; refusing recovery."
            )

    def _require_armed(self) -> None:
        try:
            self._anchor.verify()
        except RecoveryNotArmed:
            raise RecoveryPrerequisiteError(
                "the operator recovery record is not armed; run init-recovery first."
            ) from None

    def _require_clean(self) -> None:
        if not self._anchor.check(self._store).clean:
            raise RecoveryRefused(
                "the authority store does not match the operator recovery record; "
                "run verify-restore before changing a credential."
            )

    def _require_store(self) -> None:
        if not self._store.path.is_file():
            raise RecoveryRefused(
                "the authority store does not exist; run the operator bootstrap first."
            )

    def _require_account(self, account_id: str) -> Account:
        self._require_store()
        account = self._store.account(account_id)
        if account is None:
            raise RecoveryRefused(f"no account {account_id!r} in the authority store.")
        return account

    def _is_last_active_administrator(self, account: Account) -> bool:
        administrators = {self.bootstrap_administrator()}
        if account.account_id not in administrators:
            return False
        for other in self._store.accounts():
            if other.account_id == account.account_id or other.account_id not in administrators:
                continue
            if other.status == "active" and other.credential_hash is not None:
                return False
        return True

    def _confirm(self, expected: str, prompt: str) -> None:
        try:
            answer = self._console.prompt(prompt)
        except (EOFError, OSError) as error:
            raise RecoveryPrerequisiteError("operator console input ended.") from error
        if answer.strip() != expected:
            raise RecoveryRefused("confirmation phrase was not accepted.")

    def _read_new_passphrase(self, account: Account) -> str:
        try:
            first = self._console.read_secret("New passphrase: ")
            second = self._console.read_secret("Repeat new passphrase: ")
        except (EOFError, OSError) as error:
            raise RecoveryPrerequisiteError("operator console input ended.") from error
        if first != second:
            raise RecoveryRefused("passphrases did not match.")
        self._policy.require(first, hints=(account.account_id, account.login_name))
        return first

    @staticmethod
    def _hash_passphrase(passphrase: str) -> str:
        try:
            return DEFAULT_PASSWORD_PROFILE.hash_password(passphrase)
        except CredentialPolicyError as error:
            raise RecoveryRefused(
                "the new passphrase is not acceptable to the credential verifier."
            ) from error
        except LoginUnavailableError as error:
            raise RecoveryPrerequisiteError(
                "passphrase hashing is unavailable; nothing was changed."
            ) from error

    def _confirm_applied(self, event_id: int, observed_epoch: int, operator: str) -> None:
        try:
            self._anchor.record_applied(event_id, observed_epoch=observed_epoch, actor=operator)
        except AuthorityStoreError as error:
            raise RecoveryError(
                "the credential changed but the operator recovery record could not be "
                "updated; run verify-restore before further use."
            ) from error

    def _abandon_quietly(self, event_id: int, operator: str, reason: str) -> None:
        with contextlib.suppress(AuthorityStoreError):
            self._anchor.record_abandoned(event_id, actor=operator, reason=reason)


__all__ = [
    "ARM_CONFIRMATION",
    "DISABLE_ACTION",
    "DISABLE_CONFIRMATION",
    "LOCKOUT_CONFIRMATION",
    "MAX_OPERATOR_LABEL_LENGTH",
    "RECOVER_ACTION",
    "RECOVER_CONFIRMATION",
    "RESET_ACTION",
    "RESET_CONFIRMATION",
    "RESTORE_CONFIRMATION",
    "ArmReceipt",
    "ArmRecoveryRequest",
    "CredentialReceipt",
    "DisableCredentialRequest",
    "HostRecovery",
    "RecoverCredentialRequest",
    "RecoveryError",
    "RecoveryPrerequisiteError",
    "RecoveryRefused",
    "ResetCredentialRequest",
    "RestoreCheckRequest",
    "RestoreReceipt",
    "VerifyRestoreRequest",
]
