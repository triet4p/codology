"""Shared fixtures and fakes for operator session entry-point tests."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

import codology.host.operator as host_operator
from codology.host.authority.bootstrap import (
    BOOTSTRAP_CONFIRMATION,
    BootstrapRequest,
    HostBootstrapper,
)
from codology.host.authority.login import DEFAULT_THROTTLE_PROFILE, PasswordProfile, ThrottleProfile
from codology.host.authority.session import HostSession, SessionGrantSet, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.launcher import (
    PINNED_VERSION,
    PROBE_TOOL_NAME,
    LaunchObservation,
    LaunchProfile,
)
from codology.host.operator import (
    OPERATOR_TOOL_NAME,
    OperatorDiagnostic,
    OperatorDiagnosticSink,
    OperatorSession,
    OperatorSessionRequest,
)
from codology.host.rpc import (
    HostToolCall,
    HostToolDefinition,
    RpcObservation,
    RpcRefused,
    ServedCall,
    ToolReply,
)

PASSWORD = "correct horse battery staple"
NEW_PASSWORD = "a fresh entire operator passphrase"
WRONG_PASSWORD = "a wrong operator passphrase"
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


class RecordingSink:
    def __init__(self) -> None:
        self.records: list[OperatorDiagnostic] = []

    def record(self, diagnostic: OperatorDiagnostic) -> None:
        self.records.append(diagnostic)

    def text(self) -> str:
        return json.dumps([record.as_record() for record in self.records], sort_keys=True)


class FailingSink:
    def record(self, diagnostic: OperatorDiagnostic) -> None:
        raise RuntimeError("diagnostic sink is unavailable")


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
    def __init__(self, child: FakeChild, tools: Sequence[HostToolDefinition] = ()) -> None:
        self.child = child
        self.closed = False
        self.prompt_called = False
        self.tools = tuple(tools)
        self.prompts: list[str] = []

    def open(self) -> RpcObservation:
        names = tuple(tool.name for tool in self.tools) or (OPERATOR_TOOL_NAME,)
        return RpcObservation(
            protocol_version=2,
            registered_tools=names,
            observed_tools=names,
            max_frame_bytes=1024 * 1024,
            max_reassembled_bytes=1024 * 1024,
            subject="",
            tenant="",
        )

    def prompt(self, message: str) -> str:
        self.prompt_called = True
        self.prompts.append(message)
        return "prompt-1"

    def serve_one(self, handler: object) -> ServedCall:
        call = HostToolCall("call-1", "toolu-1", "host_read_query", {})
        grants = SessionGrantSet("", "", 1, (), ())
        reply = cast(Callable[[HostToolCall, SessionGrantSet], ToolReply], handler)(call, grants)
        return ServedCall(call, "answered", reply)

    def close(self) -> None:
        self.closed = True
        self.child.close()


class ChannelRecorder:
    def __init__(self) -> None:
        self.channel: FakeChannel | None = None
        self.tools: tuple[HostToolDefinition, ...] = ()
        self.options: dict[str, object] = {}

    def __call__(
        self,
        child: FakeChild,
        registry: SessionRegistry,
        ticket: HostSession,
        tools: Sequence[HostToolDefinition],
        **options: object,
    ) -> FakeChannel:
        self.tools = tuple(tools)
        self.options = options
        self.channel = FakeChannel(child, self.tools)
        return self.channel


class FailingChannel:
    def __init__(
        self,
        child: FakeChild,
        registry: SessionRegistry,
        ticket: HostSession,
        tools: Sequence[HostToolDefinition],
        **options: object,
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
    diagnostics: OperatorDiagnosticSink | None = None,
    throttle: ThrottleProfile = DEFAULT_THROTTLE_PROFILE,
) -> OperatorSession:
    return OperatorSession(
        AuthorityStore(root / "authority.sqlite3"),
        console,
        root / "guard.sqlite3",
        clock=clock if clock is not None else FakeClock(),
        password_profile=FAST,
        throttle=throttle,
        diagnostics=diagnostics,
    )


def request(
    root: Path,
    *,
    tenant: str = TENANT,
    executable: str = "omp",
) -> OperatorSessionRequest:
    return OperatorSessionRequest(
        login_name=LOGIN_NAME,
        tenant_id=tenant,
        workspace=root / "workspace",
        executable=executable,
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
