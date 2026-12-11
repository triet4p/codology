"""Tests for audited operator credential reset, disable and restore recovery."""

from __future__ import annotations

import io
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

import codology.host.console as host_console
from codology.host.authority.bootstrap import (
    BOOTSTRAP_CONFIRMATION,
    BootstrapRequest,
    HostBootstrapper,
)
from codology.host.authority.login import HostLogin, LoginRefused
from codology.host.authority.recovery import (
    ARM_CONFIRMATION,
    DISABLE_CONFIRMATION,
    LOCKOUT_CONFIRMATION,
    RECOVER_CONFIRMATION,
    RESET_CONFIRMATION,
    RESTORE_CONFIRMATION,
    ArmRecoveryRequest,
    CredentialReceipt,
    DisableCredentialRequest,
    HostRecovery,
    RecoverCredentialRequest,
    RecoveryError,
    RecoveryPrerequisiteError,
    RecoveryRefused,
    ResetCredentialRequest,
    VerifyRestoreRequest,
)
from codology.host.authority.recovery_anchor import RestoreAnchor
from codology.host.authority.recovery_records import (
    RecoveryStateConflict,
    RecoveryStateMismatch,
    RecoveryStateUnavailable,
)
from codology.host.authority.store import (
    AuthorityStore,
    CredentialConflict,
    CredentialStateConflict,
)

PASSWORD = "correct horse battery staple"
SECOND_PASSWORD = "another entire operator passphrase"
THIRD_PASSWORD = "a third distinct operator passphrase"
FOURTH_PASSWORD = "a fourth distinct operator passphrase"
FIFTH_PASSWORD = "a fifth distinct operator passphrase"
LOGIN_NAME = "alice@example.test"
OPERATOR = "operator-console"


class ScriptedConsole:
    """Test console; production uses :class:`TerminalConsole`."""

    def __init__(
        self,
        *,
        answers: tuple[str, ...] = (),
        secrets: tuple[str, ...] = (),
        trusted: bool = True,
    ) -> None:
        self.answers = list(answers)
        self.secrets = list(secrets)
        self.trusted = trusted
        self.prompts: list[str] = []

    def prompt(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError("no answer scripted")
        return self.answers.pop(0)

    def read_secret(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.secrets:
            raise EOFError("no secret scripted")
        return self.secrets.pop(0)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-recovery" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def console(
    *,
    answers: tuple[str, ...] = (),
    secrets: tuple[str, ...] = (),
    trusted: bool = True,
) -> ScriptedConsole:
    return ScriptedConsole(answers=answers, secrets=secrets, trusted=trusted)


def bootstrap(path: Path) -> None:
    HostBootstrapper(
        path, console(answers=(BOOTSTRAP_CONFIRMATION,), secrets=(PASSWORD, PASSWORD))
    ).bootstrap(
        BootstrapRequest(
            account_id="subject-1",
            login_name=LOGIN_NAME,
            tenant_id="tenant-a",
            tenant_display_name="Tenant A",
            operator_label=OPERATOR,
        )
    )


def arm(path: Path, anchor: Path) -> HostRecovery:
    recovery = HostRecovery(path, anchor, console(answers=(ARM_CONFIRMATION,)))
    recovery.arm(ArmRecoveryRequest(operator_label=OPERATOR))
    return recovery


def reset(path: Path, anchor: Path, password: str) -> CredentialReceipt:
    recovery = HostRecovery(
        path,
        anchor,
        console(answers=(RESET_CONFIRMATION,), secrets=(password, password)),
    )
    return recovery.reset_credential(
        ResetCredentialRequest(account_id="subject-1", operator_label=OPERATOR)
    )


def disable(path: Path, anchor: Path) -> CredentialReceipt:
    recovery = HostRecovery(path, anchor, console(answers=(LOCKOUT_CONFIRMATION,)))
    return recovery.disable_credential(
        DisableCredentialRequest(account_id="subject-1", operator_label=OPERATOR)
    )


def recover(path: Path, anchor: Path, password: str) -> CredentialReceipt:
    recovery = HostRecovery(
        path,
        anchor,
        console(answers=(RECOVER_CONFIRMATION,), secrets=(password, password)),
    )
    return recovery.recover_credential(
        RecoverCredentialRequest(account_id="subject-1", operator_label=OPERATOR)
    )


def login(path: Path, guard: Path, *, restore_guard: RestoreAnchor | None = None) -> HostLogin:
    return HostLogin(AuthorityStore(path), guard, restore_guard=restore_guard)


def refusal(login_boundary: HostLogin, password: str) -> LoginRefused:
    with pytest.raises(LoginRefused) as raised:
        login_boundary.login(LOGIN_NAME, password)
    return raised.value


def snapshot(path: Path, target: Path) -> None:
    shutil.copy2(path, target)
    for suffix in ("-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)


def restore(path: Path, backup: Path) -> None:
    shutil.copy2(backup, path)
    for suffix in ("-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)


def test_reset_replaces_an_active_credential_without_reading_the_old_one(root: Path) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)
    active = console(answers=(RESET_CONFIRMATION,), secrets=(SECOND_PASSWORD, SECOND_PASSWORD))

    receipt = HostRecovery(path, anchor_path, active).reset_credential(
        ResetCredentialRequest(account_id="subject-1", operator_label=OPERATOR)
    )

    assert receipt.prior_epoch == 1
    assert receipt.credential_epoch == 2
    assert receipt.status == "active"
    assert receipt.action == "credential.reset"
    assert receipt.last_admin_lockout is False
    assert active.prompts == [
        f"Type {RESET_CONFIRMATION} to replace the credential for subject-1: ",
        "New passphrase: ",
        "Repeat new passphrase: ",
    ]
    boundary = login(path, root / "guard.sqlite3")
    assert refusal(boundary, PASSWORD).reason == "credentials"
    assert boundary.login(LOGIN_NAME, SECOND_PASSWORD).credential_epoch == 2

    store = AuthorityStore(path)
    audits = [entry for entry in store.audit_entries() if entry.action == "credential.reset"]
    assert len(audits) == 1
    assert audits[0].actor == OPERATOR
    assert PASSWORD not in audits[0].detail
    assert SECOND_PASSWORD not in audits[0].detail
    assert "$argon2" not in audits[0].detail
    for secret in (PASSWORD, SECOND_PASSWORD):
        assert secret.encode("utf-8") not in path.read_bytes()
        assert secret.encode("utf-8") not in anchor_path.read_bytes()

    floor = RestoreAnchor(anchor_path).floor_for("subject-1")
    assert floor is not None
    assert floor.floor_epoch == 2
    assert floor.expected_active is True


def test_disable_requires_lockout_for_the_last_administrator_and_destroys_the_hash(
    root: Path,
) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)
    before = AuthorityStore(path).account("subject-1")
    assert before is not None

    wrong = console(answers=(DISABLE_CONFIRMATION,))
    with pytest.raises(RecoveryRefused):
        HostRecovery(path, anchor_path, wrong).disable_credential(
            DisableCredentialRequest(account_id="subject-1", operator_label=OPERATOR)
        )
    unchanged = AuthorityStore(path).account("subject-1")
    assert unchanged is not None
    assert unchanged.status == "active"
    assert unchanged.credential_epoch == before.credential_epoch
    assert unchanged.credential_hash == before.credential_hash

    receipt = disable(path, anchor_path)
    assert receipt.status == "disabled"
    assert receipt.credential_epoch == 2
    assert receipt.last_admin_lockout is True
    retired = AuthorityStore(path).account("subject-1")
    assert retired is not None
    assert retired.status == "disabled"
    assert retired.credential_hash is None
    assert refusal(login(path, root / "guard.sqlite3"), PASSWORD).reason == "credentials"

    audits = [
        entry
        for entry in AuthorityStore(path).audit_entries()
        if entry.action == "credential.retire"
    ]
    assert len(audits) == 1
    assert '"had_credential": true' in audits[0].detail
    assert PASSWORD not in audits[0].detail
    assert "$argon2" not in audits[0].detail

    AuthorityStore(path).set_account_status("subject-1", "active", actor="operator")
    reopened = AuthorityStore(path).account("subject-1")
    assert reopened is not None
    assert reopened.status == "active"
    assert reopened.credential_hash is None
    assert refusal(login(path, root / "guard2.sqlite3"), PASSWORD).reason == "credentials"


def test_recovery_installs_a_new_credential_and_reopens_only_that_one(root: Path) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)
    disable(path, anchor_path)

    refused = console(answers=(RESET_CONFIRMATION,), secrets=(SECOND_PASSWORD, SECOND_PASSWORD))
    with pytest.raises(RecoveryRefused):
        HostRecovery(path, anchor_path, refused).reset_credential(
            ResetCredentialRequest(account_id="subject-1", operator_label=OPERATOR)
        )
    assert refused.prompts == []
    disabled = AuthorityStore(path).account("subject-1")
    assert disabled is not None
    assert disabled.status == "disabled"

    receipt = recover(path, anchor_path, SECOND_PASSWORD)
    assert receipt.prior_epoch == 2
    assert receipt.credential_epoch == 3
    assert receipt.status == "active"
    assert receipt.action == "credential.recover"
    boundary = login(path, root / "guard.sqlite3")
    assert refusal(boundary, PASSWORD).reason == "credentials"
    assert boundary.login(LOGIN_NAME, SECOND_PASSWORD).credential_epoch == 3
    floor = RestoreAnchor(anchor_path).floor_for("subject-1")
    assert floor is not None
    assert floor.floor_epoch == 3
    assert floor.expected_active is True


def test_restore_of_an_older_authority_file_is_detected_and_revoked(root: Path) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    backup = root / "authority-backup.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)
    snapshot(path, backup)
    reset(path, anchor_path, SECOND_PASSWORD)
    disable(path, anchor_path)

    anchor = RestoreAnchor(anchor_path)
    restore(path, backup)
    boundary = login(path, root / "guard.sqlite3", restore_guard=anchor)
    assert refusal(boundary, PASSWORD).reason == "unavailable"
    report = HostRecovery(path, anchor_path, console()).check_restore_state()
    assert not report.clean
    assert [issue.kind for issue in report.issues] == ["epoch_below_floor"]
    assert report.issues[0].observed_epoch == 1
    assert report.issues[0].floor_epoch == 3

    wrong = console(answers=(DISABLE_CONFIRMATION,))
    with pytest.raises(RecoveryRefused):
        HostRecovery(path, anchor_path, wrong).verify_restore(
            VerifyRestoreRequest(operator_label=OPERATOR)
        )
    assert refusal(boundary, PASSWORD).reason == "unavailable"

    verified = HostRecovery(path, anchor_path, console(answers=(RESTORE_CONFIRMATION,)))
    receipt = verified.verify_restore(VerifyRestoreRequest(operator_label=OPERATOR))
    assert receipt.clean is True
    assert receipt.revoked_accounts == ("subject-1",)
    retired = AuthorityStore(path).account("subject-1")
    assert retired is not None
    assert retired.status == "disabled"
    assert retired.credential_hash is None
    assert retired.credential_epoch == 3
    assert refusal(boundary, PASSWORD).reason == "credentials"
    assert refusal(login(path, root / "guard-plain.sqlite3"), PASSWORD).reason == "credentials"
    assert not HostRecovery(path, anchor_path, console()).check_restore_state().issues

    recover(path, anchor_path, FOURTH_PASSWORD)
    final = login(path, root / "guard2.sqlite3", restore_guard=anchor)
    assert refusal(final, PASSWORD).reason == "credentials"
    assert refusal(final, SECOND_PASSWORD).reason == "credentials"
    assert final.login(LOGIN_NAME, FOURTH_PASSWORD).credential_epoch == 4
    restored_audits = [
        entry
        for entry in AuthorityStore(path).audit_entries()
        if entry.action == "credential.retire" and "authority-restore" in entry.detail
    ]
    assert len(restored_audits) == 1


def test_reset_rollback_does_not_revive_the_previous_credential(root: Path) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    backup = root / "authority-backup.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)
    snapshot(path, backup)
    reset(path, anchor_path, SECOND_PASSWORD)
    restore(path, backup)

    report = HostRecovery(path, anchor_path, console()).check_restore_state()
    assert [issue.kind for issue in report.issues] == ["epoch_below_floor"]
    HostRecovery(path, anchor_path, console(answers=(RESTORE_CONFIRMATION,))).verify_restore(
        VerifyRestoreRequest(operator_label=OPERATOR)
    )
    boundary = login(path, root / "guard.sqlite3", restore_guard=RestoreAnchor(anchor_path))
    assert refusal(boundary, PASSWORD).reason == "credentials"
    assert refusal(boundary, SECOND_PASSWORD).reason == "credentials"
    assert refusal(login(path, root / "guard-plain.sqlite3"), PASSWORD).reason == "credentials"
    recover(path, anchor_path, THIRD_PASSWORD)
    boundary = login(path, root / "guard2.sqlite3", restore_guard=RestoreAnchor(anchor_path))
    assert boundary.login(LOGIN_NAME, THIRD_PASSWORD).credential_epoch == 3
    assert refusal(boundary, PASSWORD).reason == "credentials"


def test_unfinished_recovery_blocks_access_until_the_operator_verifies(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)

    def failing_confirm(
        self: RestoreAnchor, event_id: int, *, observed_epoch: int, actor: str
    ) -> object:
        raise RecoveryStateUnavailable("anchor write failed")

    monkeypatch.setattr(RestoreAnchor, "record_applied", failing_confirm)
    with pytest.raises(RecoveryError):
        reset(path, anchor_path, SECOND_PASSWORD)
    monkeypatch.undo()

    account = AuthorityStore(path).account("subject-1")
    assert account is not None
    assert account.credential_epoch == 2
    report = HostRecovery(path, anchor_path, console()).check_restore_state()
    assert [issue.kind for issue in report.issues] == ["unfinished_recovery"]
    boundary = login(path, root / "guard.sqlite3", restore_guard=RestoreAnchor(anchor_path))
    assert refusal(boundary, SECOND_PASSWORD).reason == "unavailable"

    deep = HostRecovery(path, anchor_path, console(answers=(RESTORE_CONFIRMATION,)))
    receipt = deep.verify_restore(VerifyRestoreRequest(operator_label=OPERATOR))
    assert receipt.clean is True
    assert receipt.settled_events == 1
    assert receipt.revoked_accounts == ()
    assert boundary.login(LOGIN_NAME, SECOND_PASSWORD).credential_epoch == 2


def test_recovery_requires_an_armed_anchor_and_real_distinct_files(root: Path) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    bootstrap(path)
    with pytest.raises(RecoveryPrerequisiteError):
        HostRecovery(path, anchor_path, console()).disable_credential(
            DisableCredentialRequest(account_id="subject-1", operator_label=OPERATOR)
        )
    assert not anchor_path.exists()
    unchanged = AuthorityStore(path).account("subject-1")
    assert unchanged is not None
    assert unchanged.credential_epoch == 1

    with pytest.raises(RecoveryPrerequisiteError):
        HostRecovery(path, path, console())
    with pytest.raises(RecoveryPrerequisiteError):
        HostRecovery(":memory:", anchor_path, console())
    with pytest.raises(RecoveryPrerequisiteError):
        HostRecovery(path, root / "missing" / "recovery.sqlite3", console())

    foreign = root / "foreign.sqlite3"
    foreign.write_bytes(b"not a sqlite database")
    before = foreign.read_bytes()
    with pytest.raises((RecoveryStateMismatch, RecoveryStateUnavailable)):
        HostRecovery(path, foreign, console(answers=(ARM_CONFIRMATION,))).arm(
            ArmRecoveryRequest(operator_label=OPERATOR)
        )
    assert foreign.read_bytes() == before


def test_recovery_refuses_an_untrusted_console_before_collecting_a_secret(root: Path) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)
    active = console(
        answers=(RESET_CONFIRMATION,),
        secrets=(SECOND_PASSWORD, SECOND_PASSWORD),
        trusted=False,
    )
    with pytest.raises(RecoveryPrerequisiteError):
        HostRecovery(path, anchor_path, active).reset_credential(
            ResetCredentialRequest(account_id="subject-1", operator_label=OPERATOR)
        )
    assert active.prompts == []
    unchanged = AuthorityStore(path).account("subject-1")
    assert unchanged is not None
    assert unchanged.credential_epoch == 1


def test_cli_reset_and_restore_check_never_print_a_credential(root: Path) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)
    output = io.StringIO()

    code = host_console.main(
        [
            "reset",
            "--store",
            str(path),
            "--anchor",
            str(anchor_path),
            "--account-id",
            "subject-1",
            "--operator",
            OPERATOR,
        ],
        console=console(answers=(RESET_CONFIRMATION,), secrets=(SECOND_PASSWORD, SECOND_PASSWORD)),
        output=output,
    )
    assert code == 0
    assert "reset account=subject-1" in output.getvalue()
    assert "epoch=2" in output.getvalue()
    assert SECOND_PASSWORD not in output.getvalue()
    assert PASSWORD not in output.getvalue()

    check = io.StringIO()
    code = host_console.main(
        [
            "check-restore",
            "--store",
            str(path),
            "--anchor",
            str(anchor_path),
            "--operator",
            OPERATOR,
        ],
        console=console(),
        output=check,
    )
    assert code == 0
    assert "restore state=clean" in check.getvalue()

    with pytest.raises(SystemExit):
        host_console.main(
            [
                "reset",
                "--store",
                str(path),
                "--anchor",
                str(anchor_path),
                "--account-id",
                "subject-1",
                "--operator",
                OPERATOR,
                "--password",
                SECOND_PASSWORD,
            ],
            console=console(),
            output=io.StringIO(),
        )


def test_missing_anchored_account_is_retired_by_restore_verification(root: Path) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("DELETE FROM membership WHERE account_id = 'subject-1'")
        connection.execute("DELETE FROM account WHERE account_id = 'subject-1'")

    report = HostRecovery(path, anchor_path, console()).check_restore_state()
    assert [issue.kind for issue in report.issues] == ["missing_account"]
    receipt = HostRecovery(
        path, anchor_path, console(answers=(RESTORE_CONFIRMATION,))
    ).verify_restore(VerifyRestoreRequest(operator_label=OPERATOR))
    assert receipt.forgotten_accounts == ("subject-1",)
    assert receipt.clean is True
    assert RestoreAnchor(anchor_path).floor_for("subject-1") is None


def test_anchor_schema_drift_and_repeated_arming_are_rejected(root: Path) -> None:
    path = root / "authority.sqlite3"
    anchor_path = root / "recovery.sqlite3"
    bootstrap(path)
    arm(path, anchor_path)
    with pytest.raises(RecoveryStateConflict):
        HostRecovery(path, anchor_path, console(answers=(ARM_CONFIRMATION,))).arm(
            ArmRecoveryRequest(operator_label=OPERATOR)
        )
    with sqlite3.connect(anchor_path) as connection:
        connection.execute("PRAGMA user_version = 99")
    with pytest.raises(RecoveryStateMismatch):
        RestoreAnchor(anchor_path).verify()
    with sqlite3.connect(anchor_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 99


def test_store_credential_changes_are_epoch_conditional_and_erase_old_material(
    root: Path,
) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)
    store = AuthorityStore(path)
    with pytest.raises(CredentialConflict):
        store.reset_credential("subject-1", "hash-v2", actor="operator", expected_epoch=2)
    reset = store.reset_credential("subject-1", "hash-v2", actor="operator", expected_epoch=1)
    assert reset.credential_epoch == 2
    with pytest.raises(CredentialConflict):
        store.reset_credential("subject-1", "hash-v3", actor="operator", expected_epoch=1)

    retired = store.retire_credential("subject-1", actor="operator", expected_epoch=2)
    assert retired.status == "disabled"
    assert retired.credential_epoch == 3
    assert retired.credential_hash is None
    with pytest.raises(CredentialStateConflict):
        store.reset_credential("subject-1", "hash-v4", actor="operator")
    recovered = store.recover_credential("subject-1", "hash-v5", actor="operator", expected_epoch=3)
    assert recovered.status == "active"
    assert recovered.credential_epoch == 4
    with pytest.raises(CredentialStateConflict):
        store.recover_credential("subject-1", "hash-v6", actor="operator")

    floored = store.retire_credential(
        "subject-1", actor="operator", expected_epoch=4, minimum_epoch=10
    )
    assert floored.credential_epoch == 10
    assert all("hash-v" not in entry.detail for entry in store.audit_entries())
