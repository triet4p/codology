"""Tests for the console-independent host login boundary."""

from __future__ import annotations

import shutil
import sqlite3
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pytest
from argon2 import PasswordHasher, Type

from codology.host_authority import Account, AuthorityStore
from codology.host_login import (
from codology.host.authority.store import Account, AuthorityStore
from codology.host.authority.login import (
    DEFAULT_PASSWORD_PROFILE,
    CredentialPolicyError,
    HostLogin,
    LoginConfigurationError,
    LoginRefused,
    PasswordProfile,
    ThrottleProfile,
    hash_credential,
)

PASSWORD = "correct horse battery staple"
LOGIN_NAME = "alice@example.test"
OTHER_PASSWORD = "an entirely different passphrase"


@dataclass
class FakeClock:
    seconds: float = 1_000_000.0

    def __call__(self) -> float:
        return self.seconds

    def advance(self, delta: float) -> None:
        self.seconds += delta


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-login" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def open_authority(root: Path) -> AuthorityStore:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    return authority


def provision(
    authority: AuthorityStore,
    *,
    account_id: str = "subject-1",
    login_name: str = LOGIN_NAME,
    password: str = PASSWORD,
    profile: PasswordProfile = DEFAULT_PASSWORD_PROFILE,
    credential_hash: str | None = None,
) -> str:
    stored = profile.hash_password(password) if credential_hash is None else credential_hash
    authority.create_account(account_id, login_name, actor="operator", credential_hash=stored)
    return stored


def build_login(
    authority: AuthorityStore,
    root: Path,
    *,
    clock: FakeClock | None = None,
    profile: PasswordProfile = DEFAULT_PASSWORD_PROFILE,
    throttle: ThrottleProfile | None = None,
) -> HostLogin:
    return HostLogin(
        authority,
        root / "login-guard.sqlite3",
        profile=profile,
        throttle=ThrottleProfile() if throttle is None else throttle,
        clock=FakeClock() if clock is None else clock,
    )


def refusal(login: HostLogin, login_name: object, password: object) -> LoginRefused:
    with pytest.raises(LoginRefused) as caught:
        login.login(login_name, password)
    return caught.value


def test_a_valid_credential_returns_the_internal_identity(root: Path) -> None:
    authority = open_authority(root)
    stored = provision(authority)
    login = build_login(authority, root)

    identity = login.login(LOGIN_NAME, PASSWORD)

    assert identity.account_id == "subject-1"
    assert identity.credential_epoch == 1
    account = authority.account("subject-1")
    assert account is not None
    assert account.credential_hash == stored
    assert not any(entry.action == "credential.rehash" for entry in authority.audit_entries())


def test_login_and_password_normalize_to_nfc_without_truncation(root: Path) -> None:
    authority = open_authority(root)
    login_name = "josé@example.test"
    long_password = "pässwörd-" + "x" * 64
    provision(authority, login_name=login_name, password=long_password)
    login = build_login(authority, root)

    identity = login.login(
        unicodedata.normalize("NFD", login_name),
        unicodedata.normalize("NFD", long_password),
    )

    assert identity.account_id == "subject-1"


def test_wrong_unknown_disabled_and_corrupt_material_share_one_refusal(root: Path) -> None:
    authority = open_authority(root)
    provision(authority)
    authority.create_account("subject-2", "missing@example.test", actor="operator")
    authority.create_account(
        "subject-3",
        "disabled@example.test",
        actor="operator",
        credential_hash=hash_credential(PASSWORD),
    )
    authority.set_account_status("subject-3", "disabled", actor="operator")
    authority.create_account(
        "subject-4", "corrupt@example.test", actor="operator", credential_hash="argon2id-plaintext"
    )
    authority.create_account(
        "subject-5",
        "unbounded@example.test",
        actor="operator",
        credential_hash=DEFAULT_PASSWORD_PROFILE.hash_password(PASSWORD).replace(
            "m=65536", "m=1048576"
        ),
    )
    login = build_login(authority, root)

    cases = [
        (LOGIN_NAME, "wrong password"),
        ("ghost@example.test", PASSWORD),
        ("missing@example.test", PASSWORD),
        ("disabled@example.test", PASSWORD),
        ("corrupt@example.test", PASSWORD),
        ("unbounded@example.test", PASSWORD),
    ]
    for login_name, password in cases:
        refused = refusal(login, login_name, password)
        assert refused.reason == "credentials"
        assert str(refused) == "login was not accepted"
        assert login_name not in str(refused)
        assert password not in str(refused)

    assert authority.account("subject-1") is not None
    assert authority.account("subject-2") is not None


def test_parameter_bounds_reject_material_the_library_must_not_evaluate() -> None:
    profile = DEFAULT_PASSWORD_PROFILE
    valid = profile.hash_password(PASSWORD)
    parts = valid.split("$")

    altered = [
        valid.replace("m=65536", "m=1048576"),
        valid.replace("m=65536", "m=8192"),
        valid.replace("t=3", "t=50"),
        valid.replace("p=4", "p=64"),
        valid.replace("v=19", "v=16"),
        "$argon2i$v=19$m=65536,t=3,p=4$" + parts[4] + "$" + parts[5],
        "$argon2id$v=19$m=65536,t=3,p=4$AAAA$" + parts[5],
        "",
        "x" * 600,
        "$argon2id$v=19$m=65536,t=3,p=4$!!!$!!!",
    ]
    for encoded in altered:
        with pytest.raises(CredentialPolicyError):
            profile.verify_password(encoded, PASSWORD)

    with pytest.raises(CredentialPolicyError):
        profile.verify_password(None, PASSWORD)
    with pytest.raises(CredentialPolicyError):
        profile.verify_password(valid.encode("ascii"), PASSWORD)
    with pytest.raises(CredentialPolicyError):
        profile.verify_password(valid, "")

    legacy = PasswordHasher(type=Type.I).hash(PASSWORD)
    with pytest.raises(CredentialPolicyError):
        profile.verify_password(legacy, PASSWORD)


def test_hash_credentials_use_a_fresh_library_salt(root: Path) -> None:
    first = hash_credential(PASSWORD)
    second = hash_credential(PASSWORD)

    assert first != second
    assert first.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert first.split("$")[4] != second.split("$")[4]
    assert len(first.split("$")[5]) == 43
    assert DEFAULT_PASSWORD_PROFILE.verify_password(first, PASSWORD)
    assert not DEFAULT_PASSWORD_PROFILE.verify_password(first, PASSWORD + " ")
    assert DEFAULT_PASSWORD_PROFILE.credential_is_current(first)


def test_successful_login_upgrades_an_outdated_in_bounds_hash(root: Path) -> None:
    outdated = PasswordProfile(time_cost=2, memory_cost=32_768, parallelism=2)
    authority = open_authority(root)
    provision(authority, profile=outdated)
    login = build_login(authority, root)

    identity = login.login(LOGIN_NAME, PASSWORD)

    account = authority.account("subject-1")
    assert account is not None
    assert identity.credential_epoch == 1
    assert account.credential_epoch == 1
    assert account.credential_hash is not None
    assert DEFAULT_PASSWORD_PROFILE.credential_is_current(account.credential_hash)
    assert not outdated.credential_is_current(account.credential_hash)
    rehashes = [entry for entry in authority.audit_entries() if entry.action == "credential.rehash"]
    assert len(rehashes) == 1
    assert rehashes[0].actor == "host-login"
    assert PASSWORD not in rehashes[0].detail


def test_a_competing_reset_is_not_overwritten_by_the_login_rehash(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outdated = PasswordProfile(time_cost=2, memory_cost=32_768, parallelism=2)
    authority = open_authority(root)
    provision(authority, profile=outdated)
    login = build_login(authority, root)
    replacement = DEFAULT_PASSWORD_PROFILE.hash_password(OTHER_PASSWORD)
    original = AuthorityStore.rehash_credential

    def racing_reset(
        store: AuthorityStore,
        account_id: str,
        credential_hash: str,
        *,
        expected_epoch: int,
        actor: str,
    ) -> Account:
        store.reset_credential(account_id, replacement, actor="operator")
        return original(
            store, account_id, credential_hash, expected_epoch=expected_epoch, actor=actor
        )

    monkeypatch.setattr(AuthorityStore, "rehash_credential", racing_reset)

    refused = refusal(login, LOGIN_NAME, PASSWORD)
    assert refused.reason == "credentials"
    account = authority.account("subject-1")
    assert account is not None
    assert account.credential_hash == replacement
    assert account.credential_epoch == 2

    monkeypatch.undo()
    identity = login.login(LOGIN_NAME, OTHER_PASSWORD)
    assert identity.credential_epoch == 2


def test_repeated_failures_lock_the_account_across_a_restart(root: Path) -> None:
    throttle = ThrottleProfile(
        account_failures=3,
        account_window_seconds=60.0,
        account_lockout_seconds=120.0,
        host_failures=1_000,
        host_window_seconds=600.0,
        host_lockout_seconds=60.0,
    )
    clock = FakeClock()
    authority = open_authority(root)
    provision(authority)
    login = build_login(authority, root, clock=clock, throttle=throttle)

    for _ in range(3):
        assert refusal(login, LOGIN_NAME, "wrong").reason == "credentials"

    throttled = refusal(login, LOGIN_NAME, PASSWORD)
    assert throttled.reason == "throttled"
    assert throttled.retry_after_seconds > 0
    assert str(throttled) == "login was not accepted"

    restarted = build_login(authority, root, clock=clock, throttle=throttle)
    assert refusal(restarted, LOGIN_NAME, PASSWORD).reason == "throttled"

    clock.advance(121.0)
    identity = restarted.login(LOGIN_NAME, PASSWORD)
    assert identity.account_id == "subject-1"


def test_unknown_login_names_are_throttled_without_being_stored(root: Path) -> None:
    throttle = ThrottleProfile(
        account_failures=3,
        account_window_seconds=60.0,
        account_lockout_seconds=120.0,
        host_failures=1_000,
        host_window_seconds=600.0,
        host_lockout_seconds=60.0,
    )
    authority = open_authority(root)
    provision(authority)
    login = build_login(authority, root, throttle=throttle)
    ghost = "ghost@example.test"

    for _ in range(3):
        assert refusal(login, ghost, PASSWORD).reason == "credentials"

    assert refusal(login, ghost, PASSWORD).reason == "throttled"
    assert ghost.encode("utf-8") not in (root / "login-guard.sqlite3").read_bytes()
    assert login.login(LOGIN_NAME, PASSWORD).account_id == "subject-1"


def test_host_wide_limit_refuses_every_account_until_the_lockout_passes(root: Path) -> None:
    throttle = ThrottleProfile(
        account_failures=100,
        account_window_seconds=60.0,
        account_lockout_seconds=60.0,
        host_failures=3,
        host_window_seconds=60.0,
        host_lockout_seconds=30.0,
    )
    clock = FakeClock()
    authority = open_authority(root)
    provision(authority)
    login = build_login(authority, root, clock=clock, throttle=throttle)

    for index in range(3):
        assert refusal(login, f"unknown-{index}@example.test", PASSWORD).reason == "credentials"

    assert refusal(login, LOGIN_NAME, PASSWORD).reason == "throttled"

    clock.advance(31.0)
    assert login.login(LOGIN_NAME, PASSWORD).account_id == "subject-1"


def test_corrupt_or_unavailable_stores_do_not_issue_identity(root: Path) -> None:
    authority = open_authority(root)
    provision(authority)
    login = build_login(authority, root)

    with sqlite3.connect(root / "authority.sqlite3") as connection:
        connection.execute("PRAGMA user_version = 99")
    unavailable = refusal(login, LOGIN_NAME, PASSWORD)
    assert unavailable.reason == "unavailable"
    assert str(unavailable) == "login was not accepted"

    other = root / "other"
    other.mkdir()
    other_authority = open_authority(other)
    provision(other_authority)
    with sqlite3.connect(other / "login-guard.sqlite3") as connection:
        connection.execute("CREATE TABLE purchase_orders (key TEXT PRIMARY KEY)")
    other_login = build_login(other_authority, other)
    assert refusal(other_login, LOGIN_NAME, PASSWORD).reason == "unavailable"

    guard_schema = other / "guard-schema"
    guard_schema.mkdir()
    guard_authority = open_authority(guard_schema)
    provision(guard_authority)
    guard_login = build_login(guard_authority, guard_schema)
    guard_login.login(LOGIN_NAME, PASSWORD)
    with sqlite3.connect(guard_schema / "login-guard.sqlite3") as connection:
        connection.execute("PRAGMA user_version = 7")
    assert refusal(guard_login, LOGIN_NAME, PASSWORD).reason == "unavailable"


def test_invalid_input_is_refused_before_any_attempt_is_recorded(root: Path) -> None:
    authority = open_authority(root)
    provision(authority)
    login = build_login(authority, root)

    cases: list[tuple[object, object]] = [
        (None, PASSWORD),
        (123, PASSWORD),
        ("", PASSWORD),
        (" " + LOGIN_NAME, PASSWORD),
        ("a" * 300, PASSWORD),
        (LOGIN_NAME, None),
        (LOGIN_NAME, ""),
        (LOGIN_NAME, "x" * 2_000),
    ]
    for login_name, password in cases:
        refused = refusal(login, login_name, password)
        assert refused.reason == "credentials"
        assert str(refused) == "login was not accepted"

    assert not (root / "login-guard.sqlite3").exists()


def test_configuration_rejects_memory_guards_missing_parents_and_bad_profiles(
    root: Path,
) -> None:
    authority = open_authority(root)

    with pytest.raises(LoginConfigurationError):
        HostLogin(authority, ":memory:")
    with pytest.raises(LoginConfigurationError):
        HostLogin(authority, root / "missing" / "login-guard.sqlite3")
    with pytest.raises(LoginConfigurationError):
        HostLogin(authority, root / "authority.sqlite3")
    with pytest.raises(LoginConfigurationError):
        PasswordProfile(time_cost=99, memory_cost=65_536, parallelism=4)
    with pytest.raises(LoginConfigurationError):
        PasswordProfile(time_cost=3, memory_cost=65_536, parallelism=4, salt_len=4)
    with pytest.raises(LoginConfigurationError):
        ThrottleProfile(account_failures=0)


def test_no_password_or_stored_hash_leaks_into_guard_or_audit(root: Path) -> None:
    outdated = PasswordProfile(time_cost=2, memory_cost=32_768, parallelism=2)
    authority = open_authority(root)
    provision(authority, profile=outdated)
    login = build_login(authority, root)

    identity = login.login(LOGIN_NAME, PASSWORD)
    assert identity.account_id == "subject-1"

    for path in (root / "authority.sqlite3", root / "login-guard.sqlite3"):
        data = path.read_bytes()
        assert PASSWORD.encode("utf-8") not in data
    for entry in authority.audit_entries():
        assert PASSWORD not in entry.detail
        assert "$argon2" not in entry.detail
