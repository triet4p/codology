"""Tests for operator-only role and permission grants through the host console."""

from __future__ import annotations

import io
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

import codology.host.console as host_console
from codology.host.authority.store import AuthorityStore
from codology.host.authority.bootstrap import OperatorConsole
from codology.host.authority.grants import (
    GRANT_CONFIRMATION,
    REVOKE_CONFIRMATION,
    GrantPrerequisiteError,
    GrantReceipt,
    GrantRefused,
    HostGrantAdmin,
    PermissionGrantRequest,
    RoleGrantRequest,
)
from codology.host.authority.login import LoginIdentity
from codology.host.authority.policy import (
    HostPolicyAuthority,
    OperationTarget,
    PermissionClaim,
    PolicyRefused,
)
from codology.host.authority.session import SessionRegistry
from codology.model.snapshot import DefinitionKey
from codology.read.query import Principal, authorize_read

ACCOUNT = "subject-1"
SECOND_ACCOUNT = "subject-2"
TENANT = "tenant-a"
OTHER_TENANT = "tenant-b"
SCOPE = "team1"
OTHER_SCOPE = "team2"
OPERATOR = "operator-console"
HASH_MARKER = "setup-hash-marker"
DEFINITION = DefinitionKey("purchase_order", "1.0.0")
READ_CLAIM = PermissionClaim("purchase_order", "read", "purchase_order.read")
CHILD = "child-1"
CHANNEL = "pipe-1"


class ScriptedConsole:
    """Test console; production uses :class:`TerminalConsole`."""

    def __init__(self, *, answers: tuple[str, ...] = (), trusted: bool = True) -> None:
        self._answers = list(answers)
        self._trusted = trusted
        self.prompts: list[str] = []

    @property
    def trusted(self) -> bool:
        return self._trusted

    def prompt(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self._answers:
            raise EOFError("no answer scripted")
        return self._answers.pop(0)

    def read_secret(self, prompt: str) -> str:
        raise AssertionError("grant commands must not read a secret")


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-grants" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def provision(path: Path) -> AuthorityStore:
    store = AuthorityStore(path)
    store.initialize()
    for account, login in (
        (ACCOUNT, "alice@example.test"),
        (SECOND_ACCOUNT, "bob@example.test"),
    ):
        store.create_account(account, login, actor="setup", credential_hash=HASH_MARKER)
    for tenant in (TENANT, OTHER_TENANT):
        store.create_tenant(tenant, f"Tenant {tenant}", actor="setup")
    store.add_membership(ACCOUNT, TENANT, actor="setup")
    store.add_membership(ACCOUNT, OTHER_TENANT, actor="setup")
    store.add_membership(SECOND_ACCOUNT, TENANT, actor="setup")
    return store


def role_args(
    path: Path,
    *,
    account: str = ACCOUNT,
    tenant: str = TENANT,
    role: str = "approver",
    scope: str = SCOPE,
) -> list[str]:
    return [
        "--store",
        str(path),
        "--account-id",
        account,
        "--tenant-id",
        tenant,
        "--role",
        role,
        "--scope",
        scope,
        "--operator",
        OPERATOR,
    ]


def permission_args(
    path: Path, *, tenant: str = TENANT, scope: str = SCOPE, action: str = "read"
) -> list[str]:
    return [
        "--store",
        str(path),
        "--account-id",
        ACCOUNT,
        "--tenant-id",
        tenant,
        "--operation",
        "query",
        "--definition",
        "purchase_order",
        "--action",
        action,
        "--scope",
        scope,
        "--operator",
        OPERATOR,
    ]


def run(command: str, args: list[str], console: OperatorConsole | None, output: io.StringIO) -> int:
    return host_console.main([command, *args], console=console, output=output)


def test_cli_role_grant_and_revoke_are_visible_to_an_independent_reader(root: Path) -> None:
    path = root / "authority.sqlite3"
    provision(path)

    granted_output = io.StringIO()
    assert (
        run(
            "grant-role",
            role_args(path),
            ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
            granted_output,
        )
        == 0
    )
    assert (
        "role.grant account=subject-1 tenant=tenant-a scope=team1 target=role/approver"
        in granted_output.getvalue()
    )
    assert HASH_MARKER not in granted_output.getvalue()

    assert (
        run(
            "grant-role",
            role_args(path, role="viewer", scope=OTHER_SCOPE),
            ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
            io.StringIO(),
        )
        == 0
    )
    assert (
        run(
            "grant-role",
            role_args(path, tenant=OTHER_TENANT),
            ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
            io.StringIO(),
        )
        == 0
    )
    reader = AuthorityStore(path)
    before = reader.authority_for(ACCOUNT, TENANT)
    assert before is not None
    assert {(grant.role_code, grant.scope) for grant in before.roles} == {
        ("approver", SCOPE),
        ("viewer", OTHER_SCOPE),
    }

    revoked_output = io.StringIO()
    assert (
        run(
            "revoke-role",
            role_args(path),
            ScriptedConsole(answers=(REVOKE_CONFIRMATION,)),
            revoked_output,
        )
        == 0
    )
    assert (
        "role.revoke account=subject-1 tenant=tenant-a scope=team1 target=role/approver"
        in revoked_output.getvalue()
    )
    assert HASH_MARKER not in revoked_output.getvalue()

    reopened = AuthorityStore(path)
    after = reopened.authority_for(ACCOUNT, TENANT)
    assert after is not None
    assert {(grant.role_code, grant.scope) for grant in after.roles} == {("viewer", OTHER_SCOPE)}
    other_tenant = reopened.authority_for(ACCOUNT, OTHER_TENANT)
    assert other_tenant is not None
    assert {(grant.role_code, grant.scope) for grant in other_tenant.roles} == {("approver", SCOPE)}

    grants = reopened.audit_entries_for_action("role.grant", limit=50)
    revokes = reopened.audit_entries_for_action("role.revoke", limit=50)
    assert len(grants) == 3
    assert len(revokes) == 1
    assert {entry.actor for entry in grants + revokes} == {OPERATOR}
    assert {entry.target_type for entry in grants + revokes} == {"role_grant"}
    assert {entry.target_id for entry in grants} == {
        f"{ACCOUNT}/{TENANT}",
        f"{ACCOUNT}/{OTHER_TENANT}",
    }
    assert {entry.target_id for entry in revokes} == {f"{ACCOUNT}/{TENANT}"}
    assert any("approver" in entry.detail and SCOPE in entry.detail for entry in grants)
    assert HASH_MARKER not in "".join(entry.detail for entry in grants + revokes)


def test_cli_permission_grant_and_revoke_change_live_h09_policy(root: Path) -> None:
    path = root / "authority.sqlite3"
    provision(path)

    assert (
        run(
            "grant-permission",
            permission_args(path),
            ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
            io.StringIO(),
        )
        == 0
    )
    assert (
        run(
            "grant-permission",
            permission_args(path, tenant=OTHER_TENANT),
            ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
            io.StringIO(),
        )
        == 0
    )
    authority = AuthorityStore(path)
    granted = authority.authority_for(ACCOUNT, TENANT)
    assert granted is not None
    assert {(g.operation, g.definition, g.action, g.scope) for g in granted.permissions} == {
        ("query", "purchase_order", "read", SCOPE)
    }

    sessions = SessionRegistry(AuthorityStore(path))
    ticket = sessions.open(LoginIdentity(ACCOUNT, 1), tenant=TENANT, child=CHILD, channel=CHANNEL)
    policy = HostPolicyAuthority(sessions)
    target = OperationTarget(
        operation="query", definition=DEFINITION, claims=(READ_CLAIM,), scopes=(SCOPE,)
    )
    decision = policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=target)
    assert decision.principal == Principal(ACCOUNT, TENANT, frozenset({"purchase_order.read"}))
    authorize_read(decision.principal, decision.read_grant, DEFINITION)

    other_ticket = sessions.open(
        LoginIdentity(ACCOUNT, 1), tenant=OTHER_TENANT, child=CHILD, channel=CHANNEL
    )
    other_decision = policy.authorize(other_ticket, child=CHILD, channel=CHANNEL, target=target)
    assert other_decision.principal.tenant == OTHER_TENANT

    assert (
        run(
            "revoke-permission",
            permission_args(path),
            ScriptedConsole(answers=(REVOKE_CONFIRMATION,)),
            io.StringIO(),
        )
        == 0
    )
    with pytest.raises(PolicyRefused):
        policy.authorize(ticket, child=CHILD, channel=CHANNEL, target=target)
    assert (
        policy.authorize(other_ticket, child=CHILD, channel=CHANNEL, target=target).principal.tenant
        == OTHER_TENANT
    )

    reopened = AuthorityStore(path)
    after = reopened.authority_for(ACCOUNT, TENANT)
    assert after is not None
    assert after.permissions == ()
    grants = reopened.audit_entries_for_action("permission.grant", limit=50)
    revokes = reopened.audit_entries_for_action("permission.revoke", limit=50)
    assert {entry.actor for entry in grants + revokes} == {OPERATOR}
    assert {entry.target_type for entry in grants + revokes} == {"permission_grant"}
    assert {entry.target_id for entry in revokes} == {f"{ACCOUNT}/{TENANT}"}
    assert HASH_MARKER not in "".join(entry.detail for entry in grants + revokes)


def test_wrong_tenant_and_revoked_membership_are_refused_before_a_prompt(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = root / "authority.sqlite3"
    provision(path)
    AuthorityStore(path).revoke_membership(SECOND_ACCOUNT, TENANT, actor="setup")

    for account, tenant in ((ACCOUNT, "tenant-missing"), (SECOND_ACCOUNT, TENANT)):
        console = ScriptedConsole(answers=(GRANT_CONFIRMATION,))
        with pytest.raises(GrantRefused):
            HostGrantAdmin(path, console).grant_role(
                RoleGrantRequest(account, tenant, "approver", SCOPE, OPERATOR)
            )
        assert console.prompts == []

    code = run(
        "grant-role",
        role_args(path, tenant="tenant-missing"),
        ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
        io.StringIO(),
    )
    assert code == 1
    assert "refused" in capsys.readouterr().err
    assert AuthorityStore(path).audit_entries_for_action("role.grant") == ()


def test_duplicate_and_missing_grants_leave_no_successful_audit(root: Path) -> None:
    path = root / "authority.sqlite3"
    provision(path)

    assert (
        run(
            "grant-role",
            role_args(path),
            ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
            io.StringIO(),
        )
        == 0
    )
    assert len(AuthorityStore(path).audit_entries_for_action("role.grant")) == 1
    assert (
        run(
            "grant-role",
            role_args(path),
            ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
            io.StringIO(),
        )
        == 1
    )
    assert len(AuthorityStore(path).audit_entries_for_action("role.grant")) == 1
    assert (
        run(
            "revoke-role",
            role_args(path, role="absent"),
            ScriptedConsole(answers=(REVOKE_CONFIRMATION,)),
            io.StringIO(),
        )
        == 1
    )
    assert AuthorityStore(path).audit_entries_for_action("role.revoke") == ()

    assert (
        run(
            "revoke-role",
            role_args(path),
            ScriptedConsole(answers=(REVOKE_CONFIRMATION,)),
            io.StringIO(),
        )
        == 0
    )
    assert len(AuthorityStore(path).audit_entries_for_action("role.revoke")) == 1
    assert (
        run(
            "revoke-role",
            role_args(path),
            ScriptedConsole(answers=(REVOKE_CONFIRMATION,)),
            io.StringIO(),
        )
        == 1
    )
    assert len(AuthorityStore(path).audit_entries_for_action("role.revoke")) == 1
    authority = AuthorityStore(path).authority_for(ACCOUNT, TENANT)
    assert authority is not None
    assert authority.roles == ()


def test_redirected_terminal_and_cancelled_confirmation_change_nothing(root: Path) -> None:
    path = root / "authority.sqlite3"
    provision(path)
    args = role_args(path)
    redirected = host_console.TerminalConsole(
        input_stream=io.StringIO(), output_stream=io.StringIO()
    )
    assert redirected.trusted is False
    assert run("grant-role", args, redirected, io.StringIO()) == 1
    with pytest.raises(GrantPrerequisiteError):
        HostGrantAdmin(path, redirected).grant_role(
            RoleGrantRequest(ACCOUNT, TENANT, "approver", SCOPE, OPERATOR)
        )

    cancelling = ScriptedConsole(answers=("no",))
    assert run("grant-role", args, cancelling, io.StringIO()) == 1
    assert any(
        all(
            part in prompt
            for part in ("account=subject-1", "tenant=tenant-a", "scope=team1", "role=approver")
        )
        for prompt in cancelling.prompts
    )
    assert run("grant-role", args, ScriptedConsole(), io.StringIO()) == 1

    store = AuthorityStore(path)
    authority = store.authority_for(ACCOUNT, TENANT)
    assert authority is not None
    assert authority.roles == ()
    assert store.audit_entries_for_action("role.grant") == ()


def test_missing_or_foreign_store_is_refused_without_rebootstrap(root: Path) -> None:
    missing = root / "missing.sqlite3"
    assert (
        run(
            "grant-role",
            role_args(missing),
            ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
            io.StringIO(),
        )
        == 1
    )
    assert not missing.exists()

    foreign = root / "business.sqlite3"
    with sqlite3.connect(foreign) as connection:
        connection.execute("CREATE TABLE purchase_orders (id INTEGER PRIMARY KEY, amount INTEGER)")
        connection.execute("INSERT INTO purchase_orders (amount) VALUES (42)")
    before = foreign.read_bytes()
    assert (
        run(
            "grant-role",
            role_args(foreign),
            ScriptedConsole(answers=(GRANT_CONFIRMATION,)),
            io.StringIO(),
        )
        == 1
    )
    assert foreign.read_bytes() == before


def test_service_receipt_and_prompt_carry_only_explicit_metadata(root: Path) -> None:
    path = root / "authority.sqlite3"
    provision(path)
    console = ScriptedConsole(answers=(GRANT_CONFIRMATION,))

    receipt = HostGrantAdmin(path, console).grant_permission(
        PermissionGrantRequest(
            account_id=ACCOUNT,
            tenant_id=TENANT,
            operation="query",
            definition="purchase_order",
            action="read",
            scope=SCOPE,
            operator_label=OPERATOR,
        )
    )

    assert receipt == GrantReceipt(
        ACCOUNT, TENANT, SCOPE, "permission.grant", "query/purchase_order/read"
    )
    assert any(
        all(
            part in prompt
            for part in (
                "operation=query",
                "definition=purchase_order",
                "action=read",
                "scope=team1",
                "account=subject-1",
                "tenant=tenant-a",
            )
        )
        for prompt in console.prompts
    )
    assert HASH_MARKER not in repr(receipt)
    assert HASH_MARKER not in "".join(console.prompts)
