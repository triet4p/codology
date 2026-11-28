"""Trusted terminal console and command-line path for host administration.

Run the first-administrator bootstrap and later identity provisioning outside
OMP::

    python -m codology.host_console bootstrap --store PATH --account-id ID ...

    python -m codology.host_console provision --store PATH --account-id ID ...

The passphrase is read twice at the terminal without echo. There is no
``--password`` option, no environment variable and no non-interactive switch:
a redirected stdin or stdout refuses the operation. This console is the
operator prerequisite from the host design, not an authentication protocol;
the deployment owner designates the operator and protects the store with OS
access control.
"""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Sequence
from typing import TextIO, final

from codology.host_bootstrap import (
    BOOTSTRAP_CONFIRMATION,
    PROVISION_CONFIRMATION,
    BootstrapError,
    BootstrapRequest,
    HostBootstrapper,
    OperatorConsole,
    OperatorPrerequisiteError,
    ProvisionAccountRequest,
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
        prog="python -m codology.host_console",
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
        bootstrapper = HostBootstrapper(args.store, active_console)
        if args.command == "bootstrap":
            receipt = bootstrapper.bootstrap(_bootstrap_request(args))
            print(
                f"bootstrap account={receipt.account_id} tenant={receipt.tenant_id} "
                f"membership={receipt.membership_id} audit={receipt.audit_id}",
                file=stream,
            )
        elif args.command == "provision":
            receipt = bootstrapper.provision(_provision_request(args))
            print(
                f"provision account={receipt.account_id} tenant={receipt.tenant_id} "
                f"membership={receipt.membership_id} "
                f"created_tenant={str(receipt.created_tenant).lower()} "
                f"audit={receipt.audit_id}",
                file=stream,
            )
        else:  # pragma: no cover - argparse enforces the command set
            parser.error("a command is required.")
    except BootstrapError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("cancelled", file=sys.stderr)
        return 130
    return 0


__all__ = ["BOOTSTRAP_CONFIRMATION", "PROVISION_CONFIRMATION", "TerminalConsole", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
