"""Tests for the operator-only host bootstrap and provisioning boundary."""

from __future__ import annotations

import io
import shutil
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields
from pathlib import Path
from uuid import uuid4

import pytest

import codology.host_bootstrap as host_bootstrap
import codology.host_console as host_console
from codology.host_authority import AuthorityStore
from codology.host_authority_schema import SCHEMA_VERSION
from codology.host_bootstrap import (
    BOOTSTRAP_ACTION,
    BOOTSTRAP_CONFIRMATION,
    PROVISION_ACTION,
    PROVISION_CONFIRMATION,
    BootstrapError,
    BootstrapReceipt,
    BootstrapRefused,
    BootstrapRequest,
    HostBootstrapper,
    NotBootstrapped,
    OperatorPrerequisiteError,
    ProvisionAccountRequest,
    ProvisionReceipt,
    ProvisionRefused,
    StoreAlreadyBootstrapped,
    StoreNotUsable,
)
from codology.host_login import HostLogin

PASSWORD = "correct horse battery staple"
SECOND_PASSWORD = "another entire operator passphrase"
LOGIN_NAME = "alice@example.test"
SECOND_LOGIN = "bob@example.test"
OPERATOR = "operator-console"


class ScriptedConsole:
    """Test console; production uses :class:`TerminalConsole`."""

    def __init__(
        self,
        *,
        answers: list[str] | None = None,
        secrets: list[str] | None = None,
        trusted: bool = True,
    ) -> None:
        self.answers = [] if answers is None else answers
        self.secrets = [] if secrets is None else secrets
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
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-bootstrap" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def console(
    *,
    answers: tuple[str, ...] = (BOOTSTRAP_CONFIRMATION,),
    secrets: tuple[str, ...] = (PASSWORD, PASSWORD),
    trusted: bool = True,
) -> ScriptedConsole:
    return ScriptedConsole(answers=list(answers), secrets=list(secrets), trusted=trusted)


def first_request(
    *,
    account_id: str = "subject-1",
    login_name: str = LOGIN_NAME,
    tenant_id: str = "tenant-a",
    tenant_display_name: str = "Tenant A",
    operator_label: str = OPERATOR,
) -> BootstrapRequest:
    return BootstrapRequest(
        account_id=account_id,
        login_name=login_name,
        tenant_id=tenant_id,
        tenant_display_name=tenant_display_name,
        operator_label=operator_label,
    )


def provision_request(
    *,
    account_id: str = "subject-2",
    login_name: str = SECOND_LOGIN,
    tenant_id: str = "tenant-a",
    operator_label: str = "operator-two",
    tenant_display_name: str | None = None,
) -> ProvisionAccountRequest:
    return ProvisionAccountRequest(
        account_id=account_id,
        login_name=login_name,
        tenant_id=tenant_id,
        operator_label=operator_label,
        tenant_display_name=tenant_display_name,
    )


def bootstrap(path: Path, active: ScriptedConsole | None = None) -> BootstrapReceipt:
    chosen = console() if active is None else active
    return HostBootstrapper(path, chosen).bootstrap(first_request())


def provision(
    path: Path,
    *,
    request: ProvisionAccountRequest | None = None,
    secrets: tuple[str, ...] = (SECOND_PASSWORD, SECOND_PASSWORD),
) -> ProvisionReceipt:
    active = console(
        answers=(PROVISION_CONFIRMATION,),
        secrets=secrets,
    )
    return HostBootstrapper(path, active).provision(
        provision_request() if request is None else request
    )


def table_names(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }


def test_bootstrap_creates_first_admin_tenant_membership_and_audit_atomically(root: Path) -> None:
    path = root / "authority.sqlite3"
    active = console()

    receipt = HostBootstrapper(path, active).bootstrap(first_request())

    assert receipt.account_id == "subject-1"
    assert receipt.tenant_id == "tenant-a"
    assert receipt.membership_incarnation == 1
    assert receipt.credential_epoch == 1
    assert receipt.created_tenant is True
    store = AuthorityStore(path)
    assert store.verify() == SCHEMA_VERSION
    account = store.account("subject-1")
    assert account is not None
    assert account.status == "active"
    assert account.credential_hash is not None
    assert account.credential_hash.startswith("$argon2id$")
    membership = store.membership("subject-1", "tenant-a")
    assert membership is not None
    assert membership.status == "active"
    assert membership.incarnation == 1
    authority = store.authority_for("subject-1", "tenant-a")
    assert authority is not None
    assert authority.roles == ()
    assert authority.permissions == ()

    entries = store.audit_entries()
    bootstrap_rows = [entry for entry in entries if entry.action == BOOTSTRAP_ACTION]
    assert len(bootstrap_rows) == 1
    assert bootstrap_rows[0].actor == OPERATOR
    assert bootstrap_rows[0].detail == (
        '{"account_id": "subject-1", "incarnation": 1, "membership_id": 1, "tenant_id": "tenant-a"}'
    )
    assert PASSWORD not in bootstrap_rows[0].detail
    assert "$argon2" not in bootstrap_rows[0].detail
    assert PASSWORD.encode("utf-8") not in path.read_bytes()
    assert all(PASSWORD not in prompt for prompt in active.prompts)


def test_a_long_unicode_passphrase_is_accepted_and_an_oversized_one_is_refused(
    root: Path,
) -> None:
    path = root / "authority.sqlite3"
    long_password = "pässphrase-" + "x" * 72
    receipt = HostBootstrapper(path, console(secrets=(long_password, long_password))).bootstrap(
        first_request()
    )

    identity = HostLogin(AuthorityStore(path), root / "login-guard.sqlite3").login(
        LOGIN_NAME, long_password
    )
    assert identity.account_id == receipt.account_id

    oversized = root / "oversized.sqlite3"
    too_long = "x" * 1_025
    with pytest.raises(BootstrapRefused):
        HostBootstrapper(oversized, console(secrets=(too_long, too_long))).bootstrap(
            first_request()
        )
    assert not oversized.exists()


def test_first_bootstrap_identity_logs_in_and_has_no_implicit_business_grant(root: Path) -> None:
    path = root / "authority.sqlite3"
    receipt = bootstrap(path)
    store = AuthorityStore(path)
    login = HostLogin(store, root / "login-guard.sqlite3")

    identity = login.login(LOGIN_NAME, PASSWORD)

    assert identity.account_id == receipt.account_id
    assert identity.credential_epoch == 1
    authority = store.authority_for(receipt.account_id, receipt.tenant_id)
    assert authority is not None
    assert authority.roles == ()
    assert authority.permissions == ()


def test_bootstrap_refuses_repeat_init_before_collecting_a_secret(root: Path) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)
    before = len(AuthorityStore(path).audit_entries())
    repeat = console()

    with pytest.raises(StoreAlreadyBootstrapped):
        HostBootstrapper(path, repeat).bootstrap(first_request())

    assert repeat.prompts == []
    assert repeat.secrets == [PASSWORD, PASSWORD]
    store = AuthorityStore(path)
    assert len(store.accounts()) == 1
    assert len(store.audit_entries()) == before


def test_bootstrap_refuses_an_existing_empty_authority_schema_without_repair(root: Path) -> None:
    path = root / "authority.sqlite3"
    store = AuthorityStore(path)
    store.initialize()
    active = console()

    with pytest.raises(StoreAlreadyBootstrapped):
        HostBootstrapper(path, active).bootstrap(first_request())

    assert active.prompts == []
    assert store.accounts() == ()
    assert store.audit_entries() == ()


def test_bootstrap_refuses_corrupt_or_foreign_files_without_repair(root: Path) -> None:
    corrupt = root / "corrupt.sqlite3"
    store = AuthorityStore(corrupt)
    store.initialize()
    with sqlite3.connect(corrupt) as connection:
        connection.execute("PRAGMA user_version = 99")

    with pytest.raises(StoreNotUsable):
        bootstrap(corrupt, console())
    with sqlite3.connect(corrupt) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 99
        assert connection.execute("SELECT COUNT(*) FROM account").fetchone()[0] == 0

    foreign = root / "foreign.sqlite3"
    with sqlite3.connect(foreign) as connection:
        connection.execute("CREATE TABLE purchase_orders (key TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO purchase_orders (key) VALUES ('PO-1')")
    with pytest.raises(StoreNotUsable):
        bootstrap(foreign, console())
    assert "purchase_orders" in table_names(foreign)

    not_sqlite = root / "not-sqlite.bin"
    not_sqlite.write_bytes(b"not a database")
    with pytest.raises(StoreNotUsable):
        bootstrap(not_sqlite, console())
    assert not_sqlite.read_bytes() == b"not a database"

    empty_with_version = root / "empty-version.sqlite3"
    with sqlite3.connect(empty_with_version) as connection:
        connection.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreNotUsable):
        bootstrap(empty_with_version, console())
    with sqlite3.connect(empty_with_version) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 99


def test_bootstrap_refuses_bad_operator_input_before_creating_a_store(root: Path) -> None:
    path = root / "authority.sqlite3"
    cases = [
        (console(answers=("yes",)), BootstrapRefused),
        (console(secrets=(PASSWORD, "different passphrase")), BootstrapRefused),
        (console(secrets=("short", "short")), BootstrapRefused),
        (console(secrets=("password123456", "password123456")), BootstrapRefused),
        (console(secrets=(LOGIN_NAME, LOGIN_NAME)), BootstrapRefused),
        (console(secrets=("", "")), BootstrapRefused),
        (console(trusted=False), OperatorPrerequisiteError),
    ]
    for active, expected in cases:
        with pytest.raises(expected):
            HostBootstrapper(path, active).bootstrap(first_request())
        assert not path.exists()

    for request in (
        first_request(operator_label=""),
        first_request(operator_label="agent"),
        first_request(account_id=""),
        first_request(tenant_id=" "),
        first_request(login_name="bad\nlogin"),
    ):
        active = console()
        with pytest.raises(BootstrapRefused):
            HostBootstrapper(path, active).bootstrap(request)
        assert active.prompts == []
        assert not path.exists()

    with pytest.raises(host_bootstrap.BootstrapError):
        HostBootstrapper(":memory:", console())
    with pytest.raises(host_bootstrap.BootstrapError):
        HostBootstrapper(root / "missing" / "authority.sqlite3", console())
    with pytest.raises(host_bootstrap.BootstrapRefused):
        host_bootstrap.PassphrasePolicy(min_length=4)


def test_bootstrap_rolls_back_schema_and_admin_when_audit_cannot_commit(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = root / "authority.sqlite3"

    def failing_audit(
        connection: sqlite3.Connection,
        actor: str,
        action: str,
        target_type: str,
        target_id: str,
        detail: str,
    ) -> int:
        raise sqlite3.OperationalError("audit unavailable")

    monkeypatch.setattr(host_bootstrap, "_record_audit", failing_audit)
    with pytest.raises(StoreNotUsable):
        bootstrap(path, console())
    assert path.exists()
    assert table_names(path) == set()
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0

    monkeypatch.undo()
    receipt = bootstrap(path, console())
    assert AuthorityStore(path).account(receipt.account_id) is not None


def test_concurrent_bootstrap_attempts_commit_exactly_one_first_admin(root: Path) -> None:
    path = root / "authority.sqlite3"

    def attempt() -> BootstrapReceipt | BootstrapError:
        try:
            return bootstrap(path, console())
        except BootstrapError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(attempt) for _ in range(2)]
        outcomes = [future.result() for future in futures]

    receipts = [item for item in outcomes if isinstance(item, BootstrapReceipt)]
    failures = [item for item in outcomes if isinstance(item, BootstrapError)]
    assert len(receipts) == 1
    assert len(failures) == 1
    assert isinstance(failures[0], (StoreAlreadyBootstrapped, StoreNotUsable))
    store = AuthorityStore(path)
    assert len(store.accounts()) == 1
    bootstrap_rows = [entry for entry in store.audit_entries() if entry.action == BOOTSTRAP_ACTION]
    assert len(bootstrap_rows) == 1


def test_provision_requires_a_bootstrapped_store(root: Path) -> None:
    missing = root / "missing.sqlite3"
    with pytest.raises(NotBootstrapped):
        HostBootstrapper(missing, console()).provision(provision_request())
    assert not missing.exists()

    empty = root / "empty.sqlite3"
    AuthorityStore(empty).initialize()
    active = console(
        answers=(PROVISION_CONFIRMATION,),
        secrets=(SECOND_PASSWORD, SECOND_PASSWORD),
    )
    with pytest.raises(NotBootstrapped):
        HostBootstrapper(empty, active).provision(provision_request())
    assert active.prompts == []
    assert AuthorityStore(empty).accounts() == ()

    bootstrapped = root / "authority.sqlite3"
    bootstrap(bootstrapped)
    with sqlite3.connect(bootstrapped) as connection:
        connection.execute("DELETE FROM admin_audit WHERE action = ?", (BOOTSTRAP_ACTION,))
    with pytest.raises(NotBootstrapped):
        HostBootstrapper(bootstrapped, console()).provision(provision_request())


def test_provision_adds_an_account_and_membership_without_grants_or_sessions(root: Path) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)

    receipt = provision(path)

    assert receipt.account_id == "subject-2"
    assert receipt.tenant_id == "tenant-a"
    assert receipt.membership_incarnation == 1
    assert receipt.created_tenant is False
    store = AuthorityStore(path)
    account = store.account("subject-2")
    assert account is not None and account.status == "active"
    membership = store.membership("subject-2", "tenant-a")
    assert membership is not None and membership.status == "active"
    authority = store.authority_for("subject-2", "tenant-a")
    assert authority is not None
    assert authority.roles == ()
    assert authority.permissions == ()
    entries = [entry for entry in store.audit_entries() if entry.action == PROVISION_ACTION]
    assert len(entries) == 1
    assert entries[0].actor == "operator-two"
    assert SECOND_PASSWORD not in entries[0].detail
    assert SECOND_PASSWORD.encode("utf-8") not in path.read_bytes()

    identity = HostLogin(store, root / "login-guard.sqlite3").login(SECOND_LOGIN, SECOND_PASSWORD)
    assert identity.account_id == "subject-2"


def test_provision_creates_a_new_tenant_only_when_explicitly_named(root: Path) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)

    missing_name = provision_request(tenant_id="tenant-b")
    with pytest.raises(ProvisionRefused):
        provision(path, request=missing_name)
    assert AuthorityStore(path).tenant("tenant-b") is None

    named = provision_request(tenant_id="tenant-b", tenant_display_name="Tenant B")
    receipt = provision(path, request=named)
    assert receipt.created_tenant is True
    tenant = AuthorityStore(path).tenant("tenant-b")
    assert tenant is not None and tenant.display_name == "Tenant B"

    mismatch = provision_request(
        account_id="subject-3",
        login_name="carol@example.test",
        tenant_id="tenant-b",
        tenant_display_name="Another Name",
    )
    with pytest.raises(ProvisionRefused):
        provision(path, request=mismatch)


def test_duplicate_provisioning_changes_nothing_and_keeps_one_audit_record(root: Path) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)
    provision(path)
    store = AuthorityStore(path)
    before_audit = len(store.audit_entries())

    for duplicate in (
        provision_request(),
        provision_request(account_id="subject-9"),
    ):
        with pytest.raises(ProvisionRefused):
            provision(path, request=duplicate)

    assert len(store.accounts()) == 2
    assert len(store.audit_entries()) == before_audit
    assert store.account("subject-9") is None


def test_failed_provisioning_rolls_back_the_account_and_membership(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)
    store = AuthorityStore(path)
    before_audit = len(store.audit_entries())

    def failing_audit(
        connection: sqlite3.Connection,
        actor: str,
        action: str,
        target_type: str,
        target_id: str,
        detail: str,
    ) -> int:
        raise sqlite3.OperationalError("audit unavailable")

    monkeypatch.setattr(host_bootstrap, "_record_audit", failing_audit)
    with pytest.raises(StoreNotUsable):
        provision(path)
    assert store.account("subject-2") is None
    assert store.membership("subject-2", "tenant-a") is None
    assert len(store.audit_entries()) == before_audit

    monkeypatch.undo()
    receipt = provision(path, secrets=(PASSWORD, PASSWORD))
    assert receipt.account_id == "subject-2"


def test_requests_and_cli_have_no_default_or_argument_secret_path(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_fields = {item.name for item in fields(BootstrapRequest)}
    provision_fields = {item.name for item in fields(ProvisionAccountRequest)}
    assert "password" not in request_fields
    assert "passphrase" not in request_fields
    assert "password" not in provision_fields
    assert "passphrase" not in provision_fields

    path = root / "authority.sqlite3"
    monkeypatch.setenv("CODOLOGY_HOST_PASSPHRASE", PASSWORD)
    no_secret = console(secrets=())
    with pytest.raises(OperatorPrerequisiteError):
        HostBootstrapper(path, no_secret).bootstrap(first_request())
    assert not path.exists()

    with pytest.raises(SystemExit) as rejected:
        host_console.main(
            [
                "bootstrap",
                "--store",
                str(path),
                "--account-id",
                "subject-1",
                "--login",
                LOGIN_NAME,
                "--tenant-id",
                "tenant-a",
                "--tenant-name",
                "Tenant A",
                "--operator",
                OPERATOR,
                "--password",
                PASSWORD,
            ],
            console=console(),
            output=io.StringIO(),
        )
    assert rejected.value.code == 2
    assert not path.exists()


def test_terminal_console_uses_an_interactive_tty_and_getpass_for_the_secret(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class TTY(io.StringIO):
        def isatty(self) -> bool:
            return True

    secret_prompts: list[str] = []

    def fake_getpass(prompt: str = "", *, stream: io.TextIOBase | None = None) -> str:
        secret_prompts.append(prompt)
        return PASSWORD

    monkeypatch.setattr(host_console.getpass, "getpass", fake_getpass)
    output = TTY()
    terminal = host_console.TerminalConsole(
        input_stream=TTY(f"{BOOTSTRAP_CONFIRMATION}\n"),
        output_stream=output,
    )

    receipt = HostBootstrapper(root / "authority.sqlite3", terminal).bootstrap(first_request())

    assert receipt.account_id == "subject-1"
    assert secret_prompts == ["Passphrase: ", "Repeat passphrase: "]
    assert PASSWORD not in output.getvalue()


def test_cli_bootstraps_and_provisions_without_printing_the_passphrase(root: Path) -> None:
    path = root / "authority.sqlite3"
    output = io.StringIO()

    code = host_console.main(
        [
            "bootstrap",
            "--store",
            str(path),
            "--account-id",
            "subject-1",
            "--login",
            LOGIN_NAME,
            "--tenant-id",
            "tenant-a",
            "--tenant-name",
            "Tenant A",
            "--operator",
            OPERATOR,
        ],
        console=console(),
        output=output,
    )

    assert code == 0
    assert "bootstrap account=subject-1" in output.getvalue()
    assert PASSWORD not in output.getvalue()
    assert AuthorityStore(path).account("subject-1") is not None

    provision_output = io.StringIO()
    code = host_console.main(
        [
            "provision",
            "--store",
            str(path),
            "--account-id",
            "subject-2",
            "--login",
            SECOND_LOGIN,
            "--tenant-id",
            "tenant-a",
            "--operator",
            "operator-two",
        ],
        console=console(
            answers=(PROVISION_CONFIRMATION,),
            secrets=(SECOND_PASSWORD, SECOND_PASSWORD),
        ),
        output=provision_output,
    )
    assert code == 0
    assert "provision account=subject-2" in provision_output.getvalue()
    assert SECOND_PASSWORD not in provision_output.getvalue()


def test_cli_refuses_a_non_interactive_terminal_and_has_no_environment_bypass(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = root / "authority.sqlite3"
    monkeypatch.setenv("CODOLOGY_HOST_PASSPHRASE", PASSWORD)

    code = host_console.main(
        [
            "bootstrap",
            "--store",
            str(path),
            "--account-id",
            "subject-1",
            "--login",
            LOGIN_NAME,
            "--tenant-id",
            "tenant-a",
            "--tenant-name",
            "Tenant A",
            "--operator",
            OPERATOR,
        ],
        console=None,
        output=io.StringIO(),
    )

    assert code == 1
    assert not path.exists()
    assert "interactive terminal" in capsys.readouterr().err
    terminal = host_console.TerminalConsole(
        input_stream=io.StringIO(),
        output_stream=io.StringIO(),
    )
    assert terminal.trusted is False
    with pytest.raises(OperatorPrerequisiteError):
        terminal.read_secret("Passphrase: ")

from __future__ import annotations

import io
import shutil
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields
from pathlib import Path
from uuid import uuid4

import pytest

import codology.host.authority.bootstrap as host_bootstrap
import codology.host.console as host_console
from codology.host.authority.store import AuthorityStore
from codology.host.authority.schema import SCHEMA_VERSION
from codology.host.authority.bootstrap import (
    BOOTSTRAP_ACTION,
    BOOTSTRAP_CONFIRMATION,
    PROVISION_ACTION,
    PROVISION_CONFIRMATION,
    BootstrapError,
    BootstrapReceipt,
    BootstrapRefused,
    BootstrapRequest,
    HostBootstrapper,
    NotBootstrapped,
    OperatorPrerequisiteError,
    ProvisionAccountRequest,
    ProvisionReceipt,
    ProvisionRefused,
    StoreAlreadyBootstrapped,
    StoreNotUsable,
)
from codology.host.authority.login import HostLogin

PASSWORD = "correct horse battery staple"
SECOND_PASSWORD = "another entire operator passphrase"
LOGIN_NAME = "alice@example.test"
SECOND_LOGIN = "bob@example.test"
OPERATOR = "operator-console"


class ScriptedConsole:
    """Test console; production uses :class:`TerminalConsole`."""

    def __init__(
        self,
        *,
        answers: list[str] | None = None,
        secrets: list[str] | None = None,
        trusted: bool = True,
    ) -> None:
        self.answers = [] if answers is None else answers
        self.secrets = [] if secrets is None else secrets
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
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-bootstrap" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def console(
    *,
    answers: tuple[str, ...] = (BOOTSTRAP_CONFIRMATION,),
    secrets: tuple[str, ...] = (PASSWORD, PASSWORD),
    trusted: bool = True,
) -> ScriptedConsole:
    return ScriptedConsole(answers=list(answers), secrets=list(secrets), trusted=trusted)


def first_request(
    *,
    account_id: str = "subject-1",
    login_name: str = LOGIN_NAME,
    tenant_id: str = "tenant-a",
    tenant_display_name: str = "Tenant A",
    operator_label: str = OPERATOR,
) -> BootstrapRequest:
    return BootstrapRequest(
        account_id=account_id,
        login_name=login_name,
        tenant_id=tenant_id,
        tenant_display_name=tenant_display_name,
        operator_label=operator_label,
    )


def provision_request(
    *,
    account_id: str = "subject-2",
    login_name: str = SECOND_LOGIN,
    tenant_id: str = "tenant-a",
    operator_label: str = "operator-two",
    tenant_display_name: str | None = None,
) -> ProvisionAccountRequest:
    return ProvisionAccountRequest(
        account_id=account_id,
        login_name=login_name,
        tenant_id=tenant_id,
        operator_label=operator_label,
        tenant_display_name=tenant_display_name,
    )


def bootstrap(path: Path, active: ScriptedConsole | None = None) -> BootstrapReceipt:
    chosen = console() if active is None else active
    return HostBootstrapper(path, chosen).bootstrap(first_request())


def provision(
    path: Path,
    *,
    request: ProvisionAccountRequest | None = None,
    secrets: tuple[str, ...] = (SECOND_PASSWORD, SECOND_PASSWORD),
) -> ProvisionReceipt:
    active = console(
        answers=(PROVISION_CONFIRMATION,),
        secrets=secrets,
    )
    return HostBootstrapper(path, active).provision(
        provision_request() if request is None else request
    )


def table_names(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }


def test_bootstrap_creates_first_admin_tenant_membership_and_audit_atomically(root: Path) -> None:
    path = root / "authority.sqlite3"
    active = console()

    receipt = HostBootstrapper(path, active).bootstrap(first_request())

    assert receipt.account_id == "subject-1"
    assert receipt.tenant_id == "tenant-a"
    assert receipt.membership_incarnation == 1
    assert receipt.credential_epoch == 1
    assert receipt.created_tenant is True
    store = AuthorityStore(path)
    assert store.verify() == SCHEMA_VERSION
    account = store.account("subject-1")
    assert account is not None
    assert account.status == "active"
    assert account.credential_hash is not None
    assert account.credential_hash.startswith("$argon2id$")
    membership = store.membership("subject-1", "tenant-a")
    assert membership is not None
    assert membership.status == "active"
    assert membership.incarnation == 1
    authority = store.authority_for("subject-1", "tenant-a")
    assert authority is not None
    assert authority.roles == ()
    assert authority.permissions == ()

    entries = store.audit_entries()
    bootstrap_rows = [entry for entry in entries if entry.action == BOOTSTRAP_ACTION]
    assert len(bootstrap_rows) == 1
    assert bootstrap_rows[0].actor == OPERATOR
    assert bootstrap_rows[0].detail == (
        '{"account_id": "subject-1", "incarnation": 1, "membership_id": 1, "tenant_id": "tenant-a"}'
    )
    assert PASSWORD not in bootstrap_rows[0].detail
    assert "$argon2" not in bootstrap_rows[0].detail
    assert PASSWORD.encode("utf-8") not in path.read_bytes()
    assert all(PASSWORD not in prompt for prompt in active.prompts)


def test_a_long_unicode_passphrase_is_accepted_and_an_oversized_one_is_refused(
    root: Path,
) -> None:
    path = root / "authority.sqlite3"
    long_password = "pässphrase-" + "x" * 72
    receipt = HostBootstrapper(path, console(secrets=(long_password, long_password))).bootstrap(
        first_request()
    )

    identity = HostLogin(AuthorityStore(path), root / "login-guard.sqlite3").login(
        LOGIN_NAME, long_password
    )
    assert identity.account_id == receipt.account_id

    oversized = root / "oversized.sqlite3"
    too_long = "x" * 1_025
    with pytest.raises(BootstrapRefused):
        HostBootstrapper(oversized, console(secrets=(too_long, too_long))).bootstrap(
            first_request()
        )
    assert not oversized.exists()


def test_first_bootstrap_identity_logs_in_and_has_no_implicit_business_grant(root: Path) -> None:
    path = root / "authority.sqlite3"
    receipt = bootstrap(path)
    store = AuthorityStore(path)
    login = HostLogin(store, root / "login-guard.sqlite3")

    identity = login.login(LOGIN_NAME, PASSWORD)

    assert identity.account_id == receipt.account_id
    assert identity.credential_epoch == 1
    authority = store.authority_for(receipt.account_id, receipt.tenant_id)
    assert authority is not None
    assert authority.roles == ()
    assert authority.permissions == ()


def test_bootstrap_refuses_repeat_init_before_collecting_a_secret(root: Path) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)
    before = len(AuthorityStore(path).audit_entries())
    repeat = console()

    with pytest.raises(StoreAlreadyBootstrapped):
        HostBootstrapper(path, repeat).bootstrap(first_request())

    assert repeat.prompts == []
    assert repeat.secrets == [PASSWORD, PASSWORD]
    store = AuthorityStore(path)
    assert len(store.accounts()) == 1
    assert len(store.audit_entries()) == before


def test_bootstrap_refuses_an_existing_empty_authority_schema_without_repair(root: Path) -> None:
    path = root / "authority.sqlite3"
    store = AuthorityStore(path)
    store.initialize()
    active = console()

    with pytest.raises(StoreAlreadyBootstrapped):
        HostBootstrapper(path, active).bootstrap(first_request())

    assert active.prompts == []
    assert store.accounts() == ()
    assert store.audit_entries() == ()


def test_bootstrap_refuses_corrupt_or_foreign_files_without_repair(root: Path) -> None:
    corrupt = root / "corrupt.sqlite3"
    store = AuthorityStore(corrupt)
    store.initialize()
    with sqlite3.connect(corrupt) as connection:
        connection.execute("PRAGMA user_version = 99")

    with pytest.raises(StoreNotUsable):
        bootstrap(corrupt, console())
    with sqlite3.connect(corrupt) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 99
        assert connection.execute("SELECT COUNT(*) FROM account").fetchone()[0] == 0

    foreign = root / "foreign.sqlite3"
    with sqlite3.connect(foreign) as connection:
        connection.execute("CREATE TABLE purchase_orders (key TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO purchase_orders (key) VALUES ('PO-1')")
    with pytest.raises(StoreNotUsable):
        bootstrap(foreign, console())
    assert "purchase_orders" in table_names(foreign)

    not_sqlite = root / "not-sqlite.bin"
    not_sqlite.write_bytes(b"not a database")
    with pytest.raises(StoreNotUsable):
        bootstrap(not_sqlite, console())
    assert not_sqlite.read_bytes() == b"not a database"

    empty_with_version = root / "empty-version.sqlite3"
    with sqlite3.connect(empty_with_version) as connection:
        connection.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreNotUsable):
        bootstrap(empty_with_version, console())
    with sqlite3.connect(empty_with_version) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 99


def test_bootstrap_refuses_bad_operator_input_before_creating_a_store(root: Path) -> None:
    path = root / "authority.sqlite3"
    cases = [
        (console(answers=("yes",)), BootstrapRefused),
        (console(secrets=(PASSWORD, "different passphrase")), BootstrapRefused),
        (console(secrets=("short", "short")), BootstrapRefused),
        (console(secrets=("password123456", "password123456")), BootstrapRefused),
        (console(secrets=(LOGIN_NAME, LOGIN_NAME)), BootstrapRefused),
        (console(secrets=("", "")), BootstrapRefused),
        (console(trusted=False), OperatorPrerequisiteError),
    ]
    for active, expected in cases:
        with pytest.raises(expected):
            HostBootstrapper(path, active).bootstrap(first_request())
        assert not path.exists()

    for request in (
        first_request(operator_label=""),
        first_request(operator_label="agent"),
        first_request(account_id=""),
        first_request(tenant_id=" "),
        first_request(login_name="bad\nlogin"),
    ):
        active = console()
        with pytest.raises(BootstrapRefused):
            HostBootstrapper(path, active).bootstrap(request)
        assert active.prompts == []
        assert not path.exists()

    with pytest.raises(host_bootstrap.BootstrapError):
        HostBootstrapper(":memory:", console())
    with pytest.raises(host_bootstrap.BootstrapError):
        HostBootstrapper(root / "missing" / "authority.sqlite3", console())
    with pytest.raises(host_bootstrap.BootstrapRefused):
        host_bootstrap.PassphrasePolicy(min_length=4)


def test_bootstrap_rolls_back_schema_and_admin_when_audit_cannot_commit(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = root / "authority.sqlite3"

    def failing_audit(
        connection: sqlite3.Connection,
        actor: str,
        action: str,
        target_type: str,
        target_id: str,
        detail: str,
    ) -> int:
        raise sqlite3.OperationalError("audit unavailable")

    monkeypatch.setattr(host_bootstrap, "_record_audit", failing_audit)
    with pytest.raises(StoreNotUsable):
        bootstrap(path, console())
    assert path.exists()
    assert table_names(path) == set()
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0

    monkeypatch.undo()
    receipt = bootstrap(path, console())
    assert AuthorityStore(path).account(receipt.account_id) is not None


def test_concurrent_bootstrap_attempts_commit_exactly_one_first_admin(root: Path) -> None:
    path = root / "authority.sqlite3"

    def attempt() -> BootstrapReceipt | BootstrapError:
        try:
            return bootstrap(path, console())
        except BootstrapError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(attempt) for _ in range(2)]
        outcomes = [future.result() for future in futures]

    receipts = [item for item in outcomes if isinstance(item, BootstrapReceipt)]
    failures = [item for item in outcomes if isinstance(item, BootstrapError)]
    assert len(receipts) == 1
    assert len(failures) == 1
    assert isinstance(failures[0], (StoreAlreadyBootstrapped, StoreNotUsable))
    store = AuthorityStore(path)
    assert len(store.accounts()) == 1
    bootstrap_rows = [entry for entry in store.audit_entries() if entry.action == BOOTSTRAP_ACTION]
    assert len(bootstrap_rows) == 1


def test_provision_requires_a_bootstrapped_store(root: Path) -> None:
    missing = root / "missing.sqlite3"
    with pytest.raises(NotBootstrapped):
        HostBootstrapper(missing, console()).provision(provision_request())
    assert not missing.exists()

    empty = root / "empty.sqlite3"
    AuthorityStore(empty).initialize()
    active = console(
        answers=(PROVISION_CONFIRMATION,),
        secrets=(SECOND_PASSWORD, SECOND_PASSWORD),
    )
    with pytest.raises(NotBootstrapped):
        HostBootstrapper(empty, active).provision(provision_request())
    assert active.prompts == []
    assert AuthorityStore(empty).accounts() == ()

    bootstrapped = root / "authority.sqlite3"
    bootstrap(bootstrapped)
    with sqlite3.connect(bootstrapped) as connection:
        connection.execute("DELETE FROM admin_audit WHERE action = ?", (BOOTSTRAP_ACTION,))
    with pytest.raises(NotBootstrapped):
        HostBootstrapper(bootstrapped, console()).provision(provision_request())


def test_provision_adds_an_account_and_membership_without_grants_or_sessions(root: Path) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)

    receipt = provision(path)

    assert receipt.account_id == "subject-2"
    assert receipt.tenant_id == "tenant-a"
    assert receipt.membership_incarnation == 1
    assert receipt.created_tenant is False
    store = AuthorityStore(path)
    account = store.account("subject-2")
    assert account is not None and account.status == "active"
    membership = store.membership("subject-2", "tenant-a")
    assert membership is not None and membership.status == "active"
    authority = store.authority_for("subject-2", "tenant-a")
    assert authority is not None
    assert authority.roles == ()
    assert authority.permissions == ()
    entries = [entry for entry in store.audit_entries() if entry.action == PROVISION_ACTION]
    assert len(entries) == 1
    assert entries[0].actor == "operator-two"
    assert SECOND_PASSWORD not in entries[0].detail
    assert SECOND_PASSWORD.encode("utf-8") not in path.read_bytes()

    identity = HostLogin(store, root / "login-guard.sqlite3").login(SECOND_LOGIN, SECOND_PASSWORD)
    assert identity.account_id == "subject-2"


def test_provision_creates_a_new_tenant_only_when_explicitly_named(root: Path) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)

    missing_name = provision_request(tenant_id="tenant-b")
    with pytest.raises(ProvisionRefused):
        provision(path, request=missing_name)
    assert AuthorityStore(path).tenant("tenant-b") is None

    named = provision_request(tenant_id="tenant-b", tenant_display_name="Tenant B")
    receipt = provision(path, request=named)
    assert receipt.created_tenant is True
    tenant = AuthorityStore(path).tenant("tenant-b")
    assert tenant is not None and tenant.display_name == "Tenant B"

    mismatch = provision_request(
        account_id="subject-3",
        login_name="carol@example.test",
        tenant_id="tenant-b",
        tenant_display_name="Another Name",
    )
    with pytest.raises(ProvisionRefused):
        provision(path, request=mismatch)


def test_duplicate_provisioning_changes_nothing_and_keeps_one_audit_record(root: Path) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)
    provision(path)
    store = AuthorityStore(path)
    before_audit = len(store.audit_entries())

    for duplicate in (
        provision_request(),
        provision_request(account_id="subject-9"),
    ):
        with pytest.raises(ProvisionRefused):
            provision(path, request=duplicate)

    assert len(store.accounts()) == 2
    assert len(store.audit_entries()) == before_audit
    assert store.account("subject-9") is None


def test_failed_provisioning_rolls_back_the_account_and_membership(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = root / "authority.sqlite3"
    bootstrap(path)
    store = AuthorityStore(path)
    before_audit = len(store.audit_entries())

    def failing_audit(
        connection: sqlite3.Connection,
        actor: str,
        action: str,
        target_type: str,
        target_id: str,
        detail: str,
    ) -> int:
        raise sqlite3.OperationalError("audit unavailable")

    monkeypatch.setattr(host_bootstrap, "_record_audit", failing_audit)
    with pytest.raises(StoreNotUsable):
        provision(path)
    assert store.account("subject-2") is None
    assert store.membership("subject-2", "tenant-a") is None
    assert len(store.audit_entries()) == before_audit

    monkeypatch.undo()
    receipt = provision(path, secrets=(PASSWORD, PASSWORD))
    assert receipt.account_id == "subject-2"


def test_requests_and_cli_have_no_default_or_argument_secret_path(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request_fields = {item.name for item in fields(BootstrapRequest)}
    provision_fields = {item.name for item in fields(ProvisionAccountRequest)}
    assert "password" not in request_fields
    assert "passphrase" not in request_fields
    assert "password" not in provision_fields
    assert "passphrase" not in provision_fields

    path = root / "authority.sqlite3"
    monkeypatch.setenv("CODOLOGY_HOST_PASSPHRASE", PASSWORD)
    no_secret = console(secrets=())
    with pytest.raises(OperatorPrerequisiteError):
        HostBootstrapper(path, no_secret).bootstrap(first_request())
    assert not path.exists()

    with pytest.raises(SystemExit) as rejected:
        host_console.main(
            [
                "bootstrap",
                "--store",
                str(path),
                "--account-id",
                "subject-1",
                "--login",
                LOGIN_NAME,
                "--tenant-id",
                "tenant-a",
                "--tenant-name",
                "Tenant A",
                "--operator",
                OPERATOR,
                "--password",
                PASSWORD,
            ],
            console=console(),
            output=io.StringIO(),
        )
    assert rejected.value.code == 2
    assert not path.exists()


def test_terminal_console_uses_an_interactive_tty_and_getpass_for_the_secret(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class TTY(io.StringIO):
        def isatty(self) -> bool:
            return True

    secret_prompts: list[str] = []

    def fake_getpass(prompt: str = "", *, stream: io.TextIOBase | None = None) -> str:
        secret_prompts.append(prompt)
        return PASSWORD

    monkeypatch.setattr(host_console.getpass, "getpass", fake_getpass)
    output = TTY()
    terminal = host_console.TerminalConsole(
        input_stream=TTY(f"{BOOTSTRAP_CONFIRMATION}\n"),
        output_stream=output,
    )

    receipt = HostBootstrapper(root / "authority.sqlite3", terminal).bootstrap(first_request())

    assert receipt.account_id == "subject-1"
    assert secret_prompts == ["Passphrase: ", "Repeat passphrase: "]
    assert PASSWORD not in output.getvalue()


def test_cli_bootstraps_and_provisions_without_printing_the_passphrase(root: Path) -> None:
    path = root / "authority.sqlite3"
    output = io.StringIO()

    code = host_console.main(
        [
            "bootstrap",
            "--store",
            str(path),
            "--account-id",
            "subject-1",
            "--login",
            LOGIN_NAME,
            "--tenant-id",
            "tenant-a",
            "--tenant-name",
            "Tenant A",
            "--operator",
            OPERATOR,
        ],
        console=console(),
        output=output,
    )

    assert code == 0
    assert "bootstrap account=subject-1" in output.getvalue()
    assert PASSWORD not in output.getvalue()
    assert AuthorityStore(path).account("subject-1") is not None

    provision_output = io.StringIO()
    code = host_console.main(
        [
            "provision",
            "--store",
            str(path),
            "--account-id",
            "subject-2",
            "--login",
            SECOND_LOGIN,
            "--tenant-id",
            "tenant-a",
            "--operator",
            "operator-two",
        ],
        console=console(
            answers=(PROVISION_CONFIRMATION,),
            secrets=(SECOND_PASSWORD, SECOND_PASSWORD),
        ),
        output=provision_output,
    )
    assert code == 0
    assert "provision account=subject-2" in provision_output.getvalue()
    assert SECOND_PASSWORD not in provision_output.getvalue()


def test_cli_refuses_a_non_interactive_terminal_and_has_no_environment_bypass(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = root / "authority.sqlite3"
    monkeypatch.setenv("CODOLOGY_HOST_PASSPHRASE", PASSWORD)

    code = host_console.main(
        [
            "bootstrap",
            "--store",
            str(path),
            "--account-id",
            "subject-1",
            "--login",
            LOGIN_NAME,
            "--tenant-id",
            "tenant-a",
            "--tenant-name",
            "Tenant A",
            "--operator",
            OPERATOR,
        ],
        console=None,
        output=io.StringIO(),
    )

    assert code == 1
    assert not path.exists()
    assert "interactive terminal" in capsys.readouterr().err
    terminal = host_console.TerminalConsole(
        input_stream=io.StringIO(),
        output_stream=io.StringIO(),
    )
    assert terminal.trusted is False
    with pytest.raises(OperatorPrerequisiteError):
        terminal.read_secret("Passphrase: ")
