# pyright: reportPrivateUsage=false
"""Tests for the parent entry point that composes login, session and child."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pytest

import codology.host_console as host_console
import codology.host_operator as host_operator
from codology.host_authority import AuthorityStore
from codology.host_bootstrap import BOOTSTRAP_CONFIRMATION, BootstrapRequest, HostBootstrapper
from codology.host_launcher import (
    PINNED_VERSION,
    PROBE_TOOL_NAME,
    LaunchObservation,
    LaunchProfile,
    LaunchRefused,
)
from codology.host_login import PasswordProfile
from codology.host_operator import (
    OPERATOR_TOOL_NAME,
    OperatorSession,
    OperatorSessionRefused,
    OperatorSessionRequest,
)
from codology.host_recovery import (
    ARM_CONFIRMATION,
    RESET_CONFIRMATION,
    ArmRecoveryRequest,
    HostRecovery,
    ResetCredentialRequest,
)
from codology.host_rpc import HostToolDefinition, RpcObservation, RpcRefused
from codology.host_session import (
    ABSOLUTE_TIMEOUT_SECONDS,
    IDLE_TIMEOUT_SECONDS,
    HostSession,
    SessionRefused,
    SessionRegistry,
)

PASSWORD = "correct horse battery staple"
NEW_PASSWORD = "a fresh entire operator passphrase"
LOGIN_NAME = "alice@example.test"
TENANT = "tenant-a"
SUBJECT = "subject-1"
FAST = PasswordProfile(time_cost=2, memory_cost=19_456, parallelism=1)

OBSERVATION = LaunchObservation(
    version=PINNED_VERSION,
    protocol_version=1,
    supported_protocol_versions=(1, 2),
    max_frame_bytes=1024 * 1024,
    max_reassembled_frame_bytes=64 * 1024 * 1024,
    tool_names=(PROBE_TOOL_NAME,),
    provider_credential_channel="none",
    session_persistence="none",
    handle_policy="pipes_only",
)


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


class InterruptConsole(ScriptedConsole):
    def prompt(self, prompt: str) -> str:
        raise KeyboardInterrupt


@dataclass(slots=True)
class FakeProcess:
    returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode


@dataclass(slots=True)
class FakeChild:
    child_id: str
    channel_id: str
    observation: LaunchObservation
    process: FakeProcess = field(default_factory=FakeProcess)
    closed: bool = False

    def close(self) -> None:
        self.closed = True
        self.process.returncode = 0

    def drain_pending_frames(self) -> list[dict[str, object]]:
        return []


class LaunchRecorder:
    def __init__(self) -> None:
        self.profile: LaunchProfile | None = None
        self.child: FakeChild | None = None

    def __call__(self, profile: LaunchProfile) -> FakeChild:
        self.profile = profile
        child = FakeChild(profile.child_id, profile.channel_id, OBSERVATION)
        self.child = child
        return child


class FakeChannel:
    def __init__(self, child: FakeChild) -> None:
        self.child = child
        self.closed = False
        self.prompt_called = False

    def open(self) -> RpcObservation:
        return RpcObservation(
            protocol_version=2,
            registered_tools=(OPERATOR_TOOL_NAME,),
            observed_tools=(OPERATOR_TOOL_NAME,),
            max_frame_bytes=1024 * 1024,
            max_reassembled_bytes=1024 * 1024,
            subject="",
            tenant="",
        )

    def close(self) -> None:
        self.closed = True
        self.child.close()


class ChannelRecorder:
    def __init__(self) -> None:
        self.channel: FakeChannel | None = None
        self.tools: tuple[HostToolDefinition, ...] = ()

    def __call__(
        self,
        child: FakeChild,
        registry: SessionRegistry,
        ticket: HostSession,
        tools: Sequence[HostToolDefinition],
    ) -> FakeChannel:
        self.tools = tuple(tools)
        self.channel = FakeChannel(child)
        return self.channel


class FailingChannel:
    def __init__(
        self,
        child: FakeChild,
        registry: SessionRegistry,
        ticket: HostSession,
        tools: Sequence[HostToolDefinition],
    ) -> None:
        self.child = child

    def open(self) -> RpcObservation:
        raise RpcRefused("config")

    def close(self) -> None:
        self.child.close()


class FakeClock:
    def __init__(self, seconds: float = 1_000_000.0) -> None:
        self.seconds = seconds

    def __call__(self) -> float:
        return self.seconds


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-operator" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    (path / "workspace").mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def bootstrap(root: Path, *, tenant: str = TENANT, password: str = PASSWORD) -> AuthorityStore:
    HostBootstrapper(
        root / "authority.sqlite3",
        ScriptedConsole(answers=(BOOTSTRAP_CONFIRMATION,), secrets=(password, password)),
    ).bootstrap(
        BootstrapRequest(
            account_id=SUBJECT,
            login_name=LOGIN_NAME,
            tenant_id=tenant,
            tenant_display_name="Tenant A",
            operator_label="operator-a",
        )
    )
    return AuthorityStore(root / "authority.sqlite3")


def session(
    root: Path,
    console: ScriptedConsole,
    *,
    clock: FakeClock | None = None,
) -> OperatorSession:
    return OperatorSession(
        AuthorityStore(root / "authority.sqlite3"),
        console,
        root / "guard.sqlite3",
        clock=clock if clock is not None else FakeClock(),
        password_profile=FAST,
    )


def request(root: Path, *, tenant: str = TENANT) -> OperatorSessionRequest:
    return OperatorSessionRequest(
        login_name=LOGIN_NAME,
        tenant_id=tenant,
        workspace=root / "workspace",
    )


def install_fakes(
    monkeypatch: pytest.MonkeyPatch,
    *,
    channel: type[FakeChannel] | type[FailingChannel] = FakeChannel,
) -> tuple[LaunchRecorder, ChannelRecorder | None]:
    launch = LaunchRecorder()
    monkeypatch.setattr(host_operator, "launch_child", launch)
    if channel is FailingChannel:
        monkeypatch.setattr(host_operator, "HostRpcChannel", FailingChannel)
        return launch, None
    channels = ChannelRecorder()
    monkeypatch.setattr(host_operator, "HostRpcChannel", channels)
    return launch, channels


def test_noninteractive_console_refuses_before_reading_or_spawning(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch)
    console = ScriptedConsole(trusted=False, secrets=(PASSWORD,))
    operator = session(root, console)

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "terminal"
    assert console.prompts == []
    assert launch.profile is None
    assert operator._registry.active_count == 0


def test_wrong_credential_refuses_without_spawning(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch)
    operator = session(root, ScriptedConsole(secrets=("a wrong operator passphrase",)))

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "credentials"
    assert launch.profile is None
    assert operator._registry.active_count == 0


def test_tenant_outside_membership_refuses_without_spawning(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = bootstrap(root)
    store.create_tenant("tenant-b", "Tenant B", actor="operator-a")
    launch, _ = install_fakes(monkeypatch)
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)))

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root, tenant="tenant-b"))

    assert refused.value.reason == "membership"
    assert launch.profile is None
    assert operator._registry.active_count == 0


def test_open_checks_and_closes_one_bound_session(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, channels = install_fakes(monkeypatch)
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)))

    receipt = operator.open(request(root))

    assert (receipt.subject, receipt.tenant) == (SUBJECT, TENANT)
    assert receipt.membership_incarnation == 1
    assert receipt.credential_epoch == 1
    assert receipt.child_version == PINNED_VERSION
    assert receipt.protocol_version == 2
    assert receipt.registered_tools == (OPERATOR_TOOL_NAME,)
    assert receipt.provider_credential_channel == "none"
    assert launch.profile is not None
    assert launch.profile.provider_credentials == "none"
    assert launch.profile.built_in_tools == ()
    assert launch.profile.workspace == root / "workspace"
    assert launch.child is not None and not launch.child.closed
    assert channels is not None and channels.channel is not None
    assert not channels.channel.prompt_called
    assert [tool.name for tool in channels.tools] == [OPERATOR_TOOL_NAME]

    ticket = operator._ticket
    registry = operator._registry
    child = operator._child
    assert ticket is not None and child is not None

    checked = operator.check()
    assert checked.state == "checked"
    assert (checked.subject, checked.tenant) == (SUBJECT, TENANT)

    closed = operator.close()
    assert closed.state == "closed"
    assert closed.child_closed is True
    assert launch.child.closed
    assert registry.active_count == 0
    with pytest.raises(SessionRefused):
        registry.authorize(ticket, child=child.child_id, channel=child.channel_id)
    with pytest.raises(OperatorSessionRefused) as after_close:
        operator.check()
    assert after_close.value.reason == "closed"


def test_idle_expiry_refuses_and_closes_the_child(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch)
    clock = FakeClock()
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)), clock=clock)
    operator.open(request(root))

    clock.seconds += IDLE_TIMEOUT_SECONDS

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.check()

    assert refused.value.reason == "expired"
    assert launch.child is not None and launch.child.closed
    assert operator._registry.active_count == 0


def test_absolute_expiry_refuses_despite_repeated_activity(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch)
    clock = FakeClock()
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)), clock=clock)
    operator.open(request(root))
    ticket = operator._ticket
    child = operator._child
    assert ticket is not None and child is not None
    start = clock.seconds

    steps = int(ABSOLUTE_TIMEOUT_SECONDS // 600.0) - 1
    for _ in range(steps):
        clock.seconds += 600.0
        operator._registry.record_activity(ticket, child=child.child_id, channel=child.channel_id)
    clock.seconds = start + ABSOLUTE_TIMEOUT_SECONDS

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.check()

    assert refused.value.reason == "expired"
    assert launch.child is not None and launch.child.closed
    assert operator._registry.active_count == 0


def test_credential_reset_revokes_the_live_session_and_changes_epoch(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    anchor = root / "recovery.sqlite3"
    HostRecovery(
        root / "authority.sqlite3",
        anchor,
        ScriptedConsole(answers=(ARM_CONFIRMATION,)),
    ).arm(ArmRecoveryRequest(operator_label="operator-a"))
    launch, _ = install_fakes(monkeypatch)
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)))
    operator.open(request(root))
    before = AuthorityStore(root / "authority.sqlite3").account(SUBJECT)
    assert before is not None

    HostRecovery(
        root / "authority.sqlite3",
        anchor,
        ScriptedConsole(answers=(RESET_CONFIRMATION,), secrets=(NEW_PASSWORD, NEW_PASSWORD)),
    ).reset_credential(ResetCredentialRequest(account_id=SUBJECT, operator_label="operator-a"))

    after = AuthorityStore(root / "authority.sqlite3").account(SUBJECT)
    assert after is not None
    assert after.credential_epoch == before.credential_epoch + 1

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.check()

    assert refused.value.reason == "revoked"
    assert launch.child is not None and launch.child.closed
    assert operator._registry.active_count == 0


def test_child_loss_refuses_and_discards_the_ticket(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch)
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)))
    operator.open(request(root))
    assert launch.child is not None
    launch.child.process.returncode = 1

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.check()

    assert refused.value.reason == "channel"
    assert operator._registry.active_count == 0
    assert operator.close().child_closed is True


def test_launch_refusal_clears_the_ticket(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bootstrap(root)

    def refuse(_profile: LaunchProfile) -> FakeChild:
        raise LaunchRefused("workspace")

    monkeypatch.setattr(host_operator, "launch_child", refuse)
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)))

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "launch"
    assert operator._registry.active_count == 0


def test_nonempty_workspace_refuses_before_any_child_process(root: Path) -> None:
    bootstrap(root)
    (root / "workspace" / "occupied.txt").write_text("occupied", encoding="utf-8")
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)))

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "launch"
    assert operator._registry.active_count == 0


def test_handshake_failure_closes_the_child_and_ticket(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch, channel=FailingChannel)
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)))

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "protocol"
    assert launch.child is not None and launch.child.closed
    assert operator._registry.active_count == 0


def test_console_session_checks_closes_and_never_echoes_the_passphrase(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, channels = install_fakes(monkeypatch)
    console = ScriptedConsole(secrets=(PASSWORD,), answers=("check", "close"))
    output = StringIO()

    code = host_console.main(
        [
            "session",
            "--store",
            str(root / "authority.sqlite3"),
            "--guard",
            str(root / "guard.sqlite3"),
            "--login",
            LOGIN_NAME,
            "--tenant-id",
            TENANT,
            "--workspace",
            str(root / "workspace"),
        ],
        console=console,
        output=output,
    )

    text = output.getvalue()
    assert code == 0
    assert "session state=open" in text
    assert "session state=checked" in text
    assert "session state=closed" in text
    assert "child_closed=true" in text
    assert PASSWORD not in text
    assert launch.child is not None and launch.child.closed
    assert channels is not None and channels.channel is not None and channels.channel.closed


def test_console_session_eof_closes_the_child_and_ticket(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch)
    output = StringIO()

    code = host_console.main(
        [
            "session",
            "--store",
            str(root / "authority.sqlite3"),
            "--guard",
            str(root / "guard.sqlite3"),
            "--login",
            LOGIN_NAME,
            "--tenant-id",
            TENANT,
            "--workspace",
            str(root / "workspace"),
        ],
        console=ScriptedConsole(secrets=(PASSWORD,)),
        output=output,
    )

    assert code == 0
    assert "session state=closed" in output.getvalue()
    assert "child_closed=true" in output.getvalue()
    assert launch.child is not None and launch.child.closed


def test_console_session_interrupt_closes_the_child(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch)
    output = StringIO()

    code = host_console.main(
        [
            "session",
            "--store",
            str(root / "authority.sqlite3"),
            "--guard",
            str(root / "guard.sqlite3"),
            "--login",
            LOGIN_NAME,
            "--tenant-id",
            TENANT,
            "--workspace",
            str(root / "workspace"),
        ],
        console=InterruptConsole(secrets=(PASSWORD,)),
        output=output,
    )

    assert code == 130
    assert "session state=closed" in output.getvalue()
    assert "child_closed=true" in output.getvalue()
    assert launch.child is not None and launch.child.closed


def test_console_session_refuses_a_redirected_terminal(root: Path) -> None:
    bootstrap(root)
    output = StringIO()
    console = ScriptedConsole(trusted=False, secrets=(PASSWORD,))

    code = host_console.main(
        [
            "session",
            "--store",
            str(root / "authority.sqlite3"),
            "--guard",
            str(root / "guard.sqlite3"),
            "--login",
            LOGIN_NAME,
            "--tenant-id",
            TENANT,
            "--workspace",
            str(root / "workspace"),
        ],
        console=console,
        output=output,
    )

    assert code == 1
    assert output.getvalue() == ""
    assert console.prompts == []
    assert PASSWORD not in output.getvalue()


@pytest.mark.skipif(shutil.which("omp") is None, reason="OMP executable is not installed")
def test_real_omp_operator_handshake_without_provider_credentials(root: Path) -> None:
    bootstrap(root)
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)))

    receipt = operator.open(request(root))

    assert (receipt.subject, receipt.tenant) == (SUBJECT, TENANT)
    assert receipt.provider_credential_channel == "none"
    assert receipt.child_version == PINNED_VERSION
    assert receipt.protocol_version == 2
    assert receipt.registered_tools == (OPERATOR_TOOL_NAME,)
    assert operator.check().state == "checked"
    closed = operator.close()
    assert closed.child_closed is True
    assert operator._registry.active_count == 0
    print(
        "REAL_OMP_OPERATOR "
        + json.dumps(
            {
                "subject": receipt.subject,
                "tenant": receipt.tenant,
                "membership": receipt.membership_incarnation,
                "epoch": receipt.credential_epoch,
                "build": receipt.child_version,
                "protocol": receipt.protocol_version,
                "tools": list(receipt.registered_tools),
                "provider_credentials": receipt.provider_credential_channel,
                "state": closed.state,
                "child_closed": closed.child_closed,
            },
            sort_keys=True,
        )
    )
