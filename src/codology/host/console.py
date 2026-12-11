"""Trusted terminal console and command-line path for host administration.

Run the first-administrator bootstrap, later identity provisioning, credential
reset/disable/recovery and restore verification outside OMP::

    python -m codology.host.console bootstrap --store PATH --account-id ID ...

    python -m codology.host.console provision --store PATH --account-id ID ...

    python -m codology.host.console init-recovery --store PATH --anchor PATH ...

    python -m codology.host.console reset --store PATH --anchor PATH --account-id ID ...

    python -m codology.host.console grant-role --store PATH --account-id ID ...
    python -m codology.host.console revoke-role --store PATH --account-id ID ...
    python -m codology.host.console grant-permission --store PATH --account-id ID ...
    python -m codology.host.console revoke-permission --store PATH --account-id ID ...

    python -m codology.host.console prepare-fixture --target PATH [--binding declared|field]

    python -m codology.host.console session --store PATH --guard PATH \\
        --login NAME --tenant-id ID --workspace PATH

The prepare-fixture command creates one fresh synthetic business SQLite file
under the isolated workspace fixture area for the local integration profile.
It never reads credentials, touches the authority store or uses OMP/RPC.

The session command is the operator entry point: it reads the passphrase
without echo at the trusted terminal, verifies the credential, requires the
tenant to be an active membership, binds an in-memory session, launches the
pinned OMP child with no provider or business credential, opens the
non-business RPC channel, and then accepts ``check`` and ``close`` commands.
It sends no prompt and runs no model turn. An optional ``--diagnostics PATH``
appends sanitized JSON-lines refusal records for the operator and prints the
same stage/reason summary; it never carries a secret, hash, token, account or
tenant identity, raw backend error or protocol frame.

Grant changes name one account, tenant, scope and exact role or
operation/definition/action tuple. They require the same trusted terminal and
an explicit GRANT/REVOKE confirmation; terminal trust is not OS access control.

The passphrase is read twice at the terminal without echo. There is no
``--password`` option, no environment variable and no non-interactive switch:
a redirected stdin or stdout refuses the operation. This console is the
operator prerequisite from the host design, not an authentication protocol;
the deployment owner designates the operator and protects the store, the
recovery anchor and this console with OS access control.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO, final

from codology.host.authority.bootstrap import (
    BOOTSTRAP_CONFIRMATION,
    PROVISION_CONFIRMATION,
    BootstrapError,
    BootstrapRequest,
    HostBootstrapper,
    OperatorConsole,
    OperatorPrerequisiteError,
    ProvisionAccountRequest,
)
from codology.host.authority.grants import (
    GrantError,
    HostGrantAdmin,
    PermissionGrantRequest,
    RoleGrantRequest,
)
from codology.host.authority.login import LoginError
from codology.host.authority.recovery import (
    ArmRecoveryRequest,
    DisableCredentialRequest,
    HostRecovery,
    RecoverCredentialRequest,
    RecoveryError,
    ResetCredentialRequest,
    RestoreCheckRequest,
    VerifyRestoreRequest,
)
from codology.host.authority.schema import AuthorityStoreError
from codology.host.authority.store import AuthorityStore
from codology.host.fixture import FixturePrepError, FixtureRequest, prepare_fixture
from codology.host.operator import (
    OperatorDiagnosticError,
    OperatorDiagnosticLog,
    OperatorSession,
    OperatorSessionError,
    OperatorSessionRefused,
    OperatorSessionRequest,
)


@final
class TerminalConsole:
    """Interactive terminal console owned by the host, not by an agent channel."""

    def __init__(
        self,
        *,
        input_stream: TextIO | None = None,
        output_stream: TextIO | None = None,
    ) -> None:
        self._input = sys.stdin if input_stream is None else input_stream
        self._output = sys.stdout if output_stream is None else output_stream

    @property
    def trusted(self) -> bool:
        try:
            return bool(self._input.isatty() and self._output.isatty())
        except (OSError, ValueError):
            return False

    def prompt(self, prompt: str) -> str:
        self._require_terminal()
        self._output.write(prompt)
        self._output.flush()
        line = self._input.readline()
        if line == "":
            raise OperatorPrerequisiteError("operator console input ended.")
        return line.rstrip("\r\n")

    def read_secret(self, prompt: str) -> str:
        self._require_terminal()
        try:
            return getpass.getpass(prompt, stream=self._output)
        except EOFError as error:
            raise OperatorPrerequisiteError("operator console input ended.") from error

    def _require_terminal(self) -> None:
        if not self.trusted:
            raise OperatorPrerequisiteError(
                "operator console is not an interactive terminal; refusing to collect a secret."
            )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m codology.host.console",
        description=(
            "Operator-only administration of the host-local authority store. "
            "No passphrase option exists; enter it at the trusted terminal."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--store",
        type=str,
        required=True,
        metavar="PATH",
        help="Host-local authority SQLite file controlled by the operator.",
    )
    common.add_argument(
        "--account-id",
        required=True,
        help="Stable internal account ID to create (never reused).",
    )
    common.add_argument(
        "--login",
        required=True,
        help="Login name the account will use at the host console.",
    )
    common.add_argument(
        "--tenant-id",
        required=True,
        help="Stable tenant ID for the membership.",
    )
    common.add_argument(
        "--operator",
        required=True,
        help="Operator-asserted audit label (not derived from OMP or the OS session).",
    )

    bootstrap = commands.add_parser(
        "bootstrap",
        parents=[common],
        help="Create the schema, first account, tenant and membership once.",
    )
    bootstrap.add_argument(
        "--tenant-name",
        required=True,
        help="Display name for the tenant created with the first account.",
    )

    provision = commands.add_parser(
        "provision",
        parents=[common],
        help="Add one account and membership to an already bootstrapped store.",
    )
    provision.add_argument(
        "--tenant-name",
        default=None,
        help="Create the tenant with this display name when it does not exist yet.",
    )

    recovery = argparse.ArgumentParser(add_help=False)
    recovery.add_argument(
        "--store",
        type=str,
        required=True,
        metavar="PATH",
        help="Host-local authority SQLite file controlled by the operator.",
    )
    recovery.add_argument(
        "--anchor",
        type=str,
        required=True,
        metavar="PATH",
        help="Operator recovery anchor kept outside the authority-store backup.",
    )
    recovery.add_argument(
        "--operator",
        required=True,
        help="Operator-asserted audit label (not derived from OMP or the OS session).",
    )

    commands.add_parser(
        "init-recovery",
        parents=[recovery],
        help="Create the recovery anchor once and record current credential floors.",
    )

    for name, help_text in (
        ("reset", "Replace one active credential; the old passphrase is never read."),
        ("disable", "Retire one credential and disable the account."),
        ("recover", "Install a new credential and re-enable a locked account."),
    ):
        command = commands.add_parser(name, parents=[recovery], help=help_text)
        command.add_argument("--account-id", required=True, help="Account to change.")

    commands.add_parser(
        "check-restore",
        parents=[recovery],
        help="Compare the authority store with the recovery anchor without changing either.",
    )
    commands.add_parser(
        "verify-restore",
        parents=[recovery],
        help="Confirm a restore and re-lock accounts older than the recovery anchor.",
    )
    grant_common = argparse.ArgumentParser(add_help=False)
    grant_common.add_argument(
        "--store",
        type=str,
        required=True,
        metavar="PATH",
        help="Host-local authority SQLite file controlled by the operator.",
    )
    grant_common.add_argument(
        "--account-id",
        required=True,
        help="Existing internal account ID; never derived from a login name.",
    )
    grant_common.add_argument(
        "--tenant-id",
        required=True,
        help="Existing tenant ID for the subject's active membership.",
    )
    grant_common.add_argument(
        "--operator",
        required=True,
        help="Operator-asserted audit label (not derived from OMP or the OS session).",
    )

    for name, help_text in (
        ("grant-role", "Grant one exact role and scope to an active membership."),
        ("revoke-role", "Revoke one exact role grant and scope."),
    ):
        command = commands.add_parser(name, parents=[grant_common], help=help_text)
        command.add_argument("--role", required=True, help="Exact role code to change.")
        command.add_argument("--scope", required=True, help="Explicit scope of the grant.")

    for name, help_text in (
        ("grant-permission", "Grant one operation/definition/action permission."),
        ("revoke-permission", "Revoke one exact permission grant."),
    ):
        command = commands.add_parser(name, parents=[grant_common], help=help_text)
        command.add_argument(
            "--operation", required=True, help="Gate operation named by the grant."
        )
        command.add_argument(
            "--definition", required=True, help="Definition identity named by the grant."
        )
        command.add_argument("--action", required=True, help="Exact action named by the grant.")
        command.add_argument("--scope", required=True, help="Explicit scope of the grant.")

    fixture = commands.add_parser(
        "prepare-fixture",
        help=(
            "Create and seed a fresh synthetic business SQLite file in the "
            "isolated workspace fixture area; an existing target is refused."
        ),
    )
    fixture.add_argument(
        "--target",
        required=True,
        metavar="RELATIVE_PATH",
        help="New .sqlite3 file under .tmp/fixtures/; never overwritten.",
    )
    fixture.add_argument(
        "--binding",
        choices=("declared", "field"),
        default="declared",
        help="Published conformance binding used for the physical columns.",
    )

    session = commands.add_parser(
        "session",
        help=(
            "Open one operator session: terminal login, tenant selector, real "
            "OMP child and session-bound stdio channel."
        ),
    )
    session.add_argument(
        "--store",
        type=str,
        required=True,
        metavar="PATH",
        help="Host-local authority SQLite file controlled by the operator.",
    )
    session.add_argument(
        "--guard",
        type=str,
        required=True,
        metavar="PATH",
        help="Dedicated durable login-guard SQLite file; never the authority store.",
    )
    session.add_argument(
        "--login",
        required=True,
        help="Login name the operator entered; the passphrase is read at the terminal.",
    )
    session.add_argument(
        "--tenant-id",
        required=True,
        help="Tenant selector that must be an active membership of the account.",
    )
    session.add_argument(
        "--workspace",
        required=True,
        metavar="PATH",
        help="Existing empty directory used as the child working directory.",
    )
    session.add_argument(
        "--executable",
        default="omp",
        help="Pinned OMP executable name on PATH (default: omp).",
    )
    session.add_argument(
        "--diagnostics",
        metavar="PATH",
        default=None,
        help=(
            "Append sanitized JSON-lines refusal diagnostics to PATH with "
            "owner-only permissions. No passphrase, hash, token, account name "
            "or raw backend error is written."
        ),
    )

    return parser


def _bootstrap_request(args: argparse.Namespace) -> BootstrapRequest:
    return BootstrapRequest(
        account_id=args.account_id,
        login_name=args.login,
        tenant_id=args.tenant_id,
        tenant_display_name=args.tenant_name,
        operator_label=args.operator,
    )


def _provision_request(args: argparse.Namespace) -> ProvisionAccountRequest:
    return ProvisionAccountRequest(
        account_id=args.account_id,
        login_name=args.login,
        tenant_id=args.tenant_id,
        operator_label=args.operator,
        tenant_display_name=args.tenant_name,
    )


def _diagnostic_log(args: argparse.Namespace) -> OperatorDiagnosticLog | None:
    """Open the opt-in sink; never let it overwrite the authority or guard file."""
    raw = getattr(args, "diagnostics", None)
    if raw is None:
        return None
    target = Path(raw).expanduser()
    protected = {
        Path(args.store).expanduser().resolve(),
        Path(args.guard).expanduser().resolve(),
    }
    if target.resolve() in protected:
        raise OperatorDiagnosticError(
            "diagnostic log must not be the authority store or login guard"
        )
    return OperatorDiagnosticLog(target)


def _diagnostic_summary(refused: OperatorSessionRefused) -> str:
    fields = [f"stage={refused.stage}", f"reason={refused.reason}"]
    if refused.detail is not None:
        fields.append(f"detail={refused.detail}")
    if refused.exception is not None:
        fields.append(f"exception={refused.exception}")
    if refused.retry_after_seconds is not None:
        fields.append(f"retry_after_seconds={refused.retry_after_seconds:g}")
    return "diagnostic " + " ".join(fields)


def _run_session(
    args: argparse.Namespace,
    console: OperatorConsole,
    stream: TextIO,
) -> int:
    """Open one operator session and accept ``check``/``close`` until it ends."""
    diagnostics = _diagnostic_log(args)
    try:
        session = OperatorSession(
            AuthorityStore(args.store), console, args.guard, diagnostics=diagnostics
        )
        receipt = session.open(
            OperatorSessionRequest(
                login_name=args.login,
                tenant_id=args.tenant_id,
                workspace=Path(args.workspace).resolve(),
                executable=args.executable,
            )
        )
        tools = ",".join(receipt.registered_tools)
        print(
            f"session state=open subject={receipt.subject} tenant={receipt.tenant} "
            f"membership={receipt.membership_incarnation} epoch={receipt.credential_epoch} "
            f"child={receipt.child_id} channel={receipt.channel_id} "
            f"build={receipt.child_version} protocol={receipt.protocol_version} "
            f"tools={tools} provider_credentials={receipt.provider_credential_channel}",
            file=stream,
        )
        try:
            while True:
                try:
                    command = console.prompt("session> ")
                except (EOFError, OSError, OperatorPrerequisiteError):
                    break
                action = command.strip()
                if action in ("close", "quit", "exit"):
                    break
                if action == "":
                    continue
                if action != "check":
                    print("session commands: check | close", file=stream)
                    continue
                try:
                    status = session.check()
                except OperatorSessionRefused as refused:
                    print("session state=refused", file=stream)
                    if diagnostics is not None:
                        print(_diagnostic_summary(refused), file=sys.stderr)
                    return 1
                print(
                    f"session state={status.state} subject={status.subject} "
                    f"tenant={status.tenant} membership={status.membership_incarnation} "
                    f"epoch={status.credential_epoch}",
                    file=stream,
                )
        finally:
            closed = session.close()
            print(
                f"session state=closed subject={closed.subject} tenant={closed.tenant} "
                f"membership={closed.membership_incarnation} "
                f"epoch={closed.credential_epoch} "
                f"child_closed={str(closed.child_closed).lower()}",
                file=stream,
            )
        return 0
    finally:
        if diagnostics is not None:
            diagnostics.close()


def main(
    argv: Sequence[str] | None = None,
    *,
    console: OperatorConsole | None = None,
    output: TextIO | None = None,
) -> int:
    """Run one administrative command; return a shell exit status."""
    parser = _parser()
    args = parser.parse_args(argv)
    stream = sys.stdout if output is None else output
    active_console = TerminalConsole(output_stream=stream) if console is None else console
    try:
        if args.command in ("bootstrap", "provision"):
            bootstrapper = HostBootstrapper(args.store, active_console)
            if args.command == "bootstrap":
                receipt = bootstrapper.bootstrap(_bootstrap_request(args))
                print(
                    f"bootstrap account={receipt.account_id} tenant={receipt.tenant_id} "
                    f"membership={receipt.membership_id} audit={receipt.audit_id}",
                    file=stream,
                )
            else:
                receipt = bootstrapper.provision(_provision_request(args))
                print(
                    f"provision account={receipt.account_id} tenant={receipt.tenant_id} "
                    f"membership={receipt.membership_id} "
                    f"created_tenant={str(receipt.created_tenant).lower()} "
                    f"audit={receipt.audit_id}",
                    file=stream,
                )
            return 0
        if args.command in (
            "grant-role",
            "revoke-role",
            "grant-permission",
            "revoke-permission",
        ):
            grants = HostGrantAdmin(args.store, active_console)
            if args.command in ("grant-role", "revoke-role"):
                role_request = RoleGrantRequest(
                    account_id=args.account_id,
                    tenant_id=args.tenant_id,
                    role=args.role,
                    scope=args.scope,
                    operator_label=args.operator,
                )
                receipt = (
                    grants.grant_role(role_request)
                    if args.command == "grant-role"
                    else grants.revoke_role(role_request)
                )
            else:
                permission_request = PermissionGrantRequest(
                    account_id=args.account_id,
                    tenant_id=args.tenant_id,
                    operation=args.operation,
                    definition=args.definition,
                    action=args.action,
                    scope=args.scope,
                    operator_label=args.operator,
                )
                receipt = (
                    grants.grant_permission(permission_request)
                    if args.command == "grant-permission"
                    else grants.revoke_permission(permission_request)
                )
            print(
                f"{receipt.action} account={receipt.account_id} "
                f"tenant={receipt.tenant_id} scope={receipt.scope} "
                f"target={receipt.target}",
                file=stream,
            )
            return 0

        if args.command == "prepare-fixture":
            receipt = prepare_fixture(FixtureRequest(args.target, args.binding))
            print(receipt.as_json(), file=stream)
            return 0
        if args.command == "session":
            return _run_session(args, active_console, stream)
        recovery = HostRecovery(args.store, args.anchor, active_console)
        if args.command == "init-recovery":
            armed = recovery.arm(ArmRecoveryRequest(operator_label=args.operator))
            print(
                f"init-recovery admin={armed.authority_admin} accounts={armed.accounts} "
                f"clean={str(armed.clean).lower()} anchor={armed.anchor_path}",
                file=stream,
            )
            return 0 if armed.clean else 2
        if args.command in ("reset", "disable", "recover"):
            if args.command == "reset":
                changed = recovery.reset_credential(
                    ResetCredentialRequest(account_id=args.account_id, operator_label=args.operator)
                )
            elif args.command == "disable":
                changed = recovery.disable_credential(
                    DisableCredentialRequest(
                        account_id=args.account_id, operator_label=args.operator
                    )
                )
            else:
                changed = recovery.recover_credential(
                    RecoverCredentialRequest(
                        account_id=args.account_id, operator_label=args.operator
                    )
                )
            print(
                f"{args.command} account={changed.account_id} action={changed.action} "
                f"status={changed.status} epoch={changed.credential_epoch} "
                f"prior_epoch={changed.prior_epoch} event={changed.event_id} "
                f"last_admin_lockout={str(changed.last_admin_lockout).lower()}",
                file=stream,
            )
            return 0
        if args.command == "check-restore":
            report = recovery.check_restore(RestoreCheckRequest(operator_label=args.operator))
            if report.clean:
                print("restore state=clean", file=stream)
                return 0
            for issue in report.issues:
                print(
                    f"restore issue={issue.kind} account={issue.account_id} "
                    f"observed_epoch={issue.observed_epoch} floor_epoch={issue.floor_epoch} "
                    f"event={issue.event_id}",
                    file=stream,
                )
            return 2
        if args.command == "verify-restore":
            restored = recovery.verify_restore(VerifyRestoreRequest(operator_label=args.operator))
            print(
                f"verify-restore clean={str(restored.clean).lower()} "
                f"revoked={len(restored.revoked_accounts)} "
                f"forgotten={len(restored.forgotten_accounts)} "
                f"settled={restored.settled_events} "
                f"remaining={len(restored.remaining_issues)}",
                file=stream,
            )
            return 0 if restored.clean else 1
        parser.error("a command is required.")
    except (
        AuthorityStoreError,
        BootstrapError,
        RecoveryError,
        GrantError,
        FixturePrepError,
        LoginError,
        OperatorSessionError,
    ) as error:
        print(f"refused: {error}", file=sys.stderr)
        if isinstance(error, OperatorSessionRefused) and getattr(args, "diagnostics", None):
            print(_diagnostic_summary(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("cancelled", file=sys.stderr)
        return 130
    return 0


__all__ = ["BOOTSTRAP_CONFIRMATION", "PROVISION_CONFIRMATION", "TerminalConsole", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
