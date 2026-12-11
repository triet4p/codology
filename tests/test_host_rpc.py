"""Tests for the session-bound local RPC channel over one launcher's pipes."""

from __future__ import annotations

import base64
import json
import shutil
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from queue import Queue
from threading import Event
from typing import cast
from uuid import uuid4

import pytest

from codology.host.authority.login import HostLogin, PasswordProfile
from codology.host.authority.session import HostSession, SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.launcher import PROBE_TOOL_NAME, LaunchObservation, OmpChild
from codology.host.rpc import (
    MAX_ARGUMENT_BYTES,
    HostRpcChannel,
    HostToolCall,
    HostToolDefinition,
    RpcRefused,
    SessionGrantSet,
    ToolReply,
)

PASSWORD = "correct horse battery staple"
LOGIN_NAME = "alice@example.test"
CHILD = "child-1"
CHANNEL = "pipe-1"
TOOL_NAME = "host_echo"
FAST = PasswordProfile(time_cost=2, memory_cost=19_456, parallelism=1)

TOOL = HostToolDefinition(
    name=TOOL_NAME,
    description="Return a fixed harmless token from the host",
    parameters={
        "type": "object",
        "properties": {"message": {"type": "string"}},
        "required": ["message"],
        "additionalProperties": False,
    },
)
OBSERVATION = LaunchObservation(
    version="omp/19.4.11",
    protocol_version=1,
    supported_protocol_versions=(1, 2),
    max_frame_bytes=1024 * 1024,
    max_reassembled_frame_bytes=64 * 1024 * 1024,
    tool_names=(PROBE_TOOL_NAME,),
    provider_credential_channel="none",
    session_persistence="none",
    handle_policy="pipes_only",
)


class QueueStream:
    """A scripted stdout stream: frames are only what the test pushes."""

    def __init__(self) -> None:
        self._queue: Queue[str | None] = Queue()

    def push(self, frame: object) -> None:
        self._queue.put(json.dumps(frame) + "\n")

    def raw(self, line: str) -> None:
        self._queue.put(line)

    def close(self) -> None:
        self._queue.put(None)

    def readline(self, size: int = -1) -> str:
        item = self._queue.get()
        if item is None:
            return ""
        if size > 0:
            return item[:size]
        return item


class RecordingStdin:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.closed = False

    def write(self, text: str) -> int:
        self.lines.append(text)
        return len(text)

    def flush(self) -> None:
        return

    def close(self) -> None:
        self.closed = True


@dataclass
class FakeChild:
    child_id: str
    channel_id: str
    observation: LaunchObservation
    stdout: QueueStream = field(default_factory=QueueStream)
    stdin: RecordingStdin = field(default_factory=RecordingStdin)
    closed: bool = False

    @property
    def process(self) -> object:
        return _Process(self.stdin, self.stdout)

    def drain_pending_frames(self) -> list[dict[str, object]]:
        return []

    def close(self) -> None:
        self.closed = True
        self.stdout.close()


@dataclass
class _Process:
    stdin: RecordingStdin
    stdout: QueueStream


@dataclass
class FakeClock:
    seconds: float = 1_000_000.0

    def __call__(self) -> float:
        return self.seconds


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-rpc" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def bind(
    root: Path, *, child: str = CHILD, channel: str = CHANNEL
) -> tuple[AuthorityStore, SessionRegistry, HostSession]:
    authority = AuthorityStore(root / "authority.sqlite3")
    authority.initialize()
    authority.create_account(
        "subject-1", LOGIN_NAME, actor="operator", credential_hash=FAST.hash_password(PASSWORD)
    )
    authority.create_tenant("tenant-a", "Tenant A", actor="operator")
    authority.add_membership("subject-1", "tenant-a", actor="operator")
    login = HostLogin(authority, root / "guard.sqlite3", profile=FAST)
    identity = login.login(LOGIN_NAME, PASSWORD)
    registry = SessionRegistry(authority)
    ticket = registry.open(identity, tenant="tenant-a", child=child, channel=channel)
    return authority, registry, ticket


def child_at(root: Path) -> FakeChild:
    return FakeChild(CHILD, CHANNEL, OBSERVATION)


def channel_for(
    fake: FakeChild, registry: SessionRegistry, ticket: HostSession, **kwargs: object
) -> HostRpcChannel:
    return HostRpcChannel(
        cast(OmpChild, fake),
        registry,
        ticket,
        [TOOL],
        **kwargs,  # type: ignore[arg-type]
    )


def script_open(stream: QueueStream, *, tool_names: list[str] | None = None) -> None:
    stream.push(
        {
            "type": "response",
            "id": "host-rpc-negotiate",
            "success": True,
            "data": {"protocolVersion": 2},
        }
    )
    stream.push(
        {
            "type": "response",
            "id": "host-rpc-register",
            "success": True,
            "data": {"toolNames": tool_names or [TOOL_NAME]},
        }
    )
    stream.push(
        {
            "type": "response",
            "id": "host-rpc-state",
            "success": True,
            "data": {"dumpTools": [{"name": name} for name in tool_names or [TOOL_NAME]]},
        }
    )


def callback(call_id: str = "call-1", arguments: object | None = None) -> dict[str, object]:
    return {
        "type": "host_tool_call",
        "id": call_id,
        "toolCallId": "toolu-1",
        "toolName": TOOL_NAME,
        "arguments": {"message": "hello"} if arguments is None else arguments,
    }


def results(stream: RecordingStdin) -> list[dict[str, object]]:
    return [
        cast(dict[str, object], json.loads(line))
        for line in stream.lines
        if "host_tool_result" in line
    ]


def echo(call: HostToolCall, _grants: SessionGrantSet) -> ToolReply:
    return ToolReply(("host-ok",))


def test_open_negotiates_registers_and_observes_bound_channel(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    script_open(fake.stdout)
    observation = channel_for(fake, registry, ticket).open()
    assert observation.protocol_version == 2
    assert observation.registered_tools == (TOOL_NAME,)
    assert observation.observed_tools == (TOOL_NAME,)
    assert (observation.subject, observation.tenant) == ("subject-1", "tenant-a")
    commands = [cast(dict[str, object], json.loads(line)) for line in fake.stdin.lines]
    assert [command.get("type") for command in commands] == [
        "negotiate_protocol",
        "set_host_tools",
        "get_state",
    ]
    assert commands[0].get("protocolVersion") == 2
    tools = cast(list[object], cast(dict[str, object], commands[1].get("tools")))
    assert cast(dict[str, object], tools[0]).get("name") == TOOL_NAME
    assert all(
        marker not in "".join(fake.stdin.lines)
        for marker in ("password", "credential", "dsn", 'tenant", "subject-1')
    )


def test_open_refuses_wrong_binding_before_sending_any_command(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = FakeChild("other-child", CHANNEL, OBSERVATION)
    script_open(fake.stdout)
    with pytest.raises(RpcRefused) as refused:
        channel_for(fake, registry, ticket).open()
    assert refused.value.reason == "session"
    assert fake.stdin.lines == []


def test_callback_rechecks_live_membership_before_handler(root: Path) -> None:
    authority, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    script_open(fake.stdout)
    channel.open()
    authority.revoke_membership("subject-1", "tenant-a", actor="operator")
    fake.stdout.push(callback())
    served = channel.serve_one(echo)
    assert served.outcome == "refused"
    assert results(fake.stdin)[0].get("isError") is True
    with pytest.raises(RpcRefused):
        channel.serve_one(echo)


def test_callback_arguments_outside_schema_are_refused(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    script_open(fake.stdout)
    channel.open()
    fake.stdout.push(callback(arguments={"message": "hello", "subject": "subject-1"}))
    with pytest.raises(RpcRefused) as refused:
        channel.serve_one(echo)
    assert refused.value.reason == "tool"
    assert results(fake.stdin) == []


def test_oversized_argument_is_refused(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    script_open(fake.stdout)
    channel.open()
    fake.stdout.push(callback(arguments={"message": "x" * (MAX_ARGUMENT_BYTES + 1)}))
    with pytest.raises(RpcRefused) as refused:
        channel.serve_one(echo)
    assert refused.value.reason == "limit"
    assert results(fake.stdin) == []


def test_duplicate_json_keys_and_extra_fields_fail_closed(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    fake.stdout.raw(
        '{"type":"response","id":"host-rpc-negotiate","success":true,'
        '"success":true,"data":{"protocolVersion":2}}\n'
    )
    with pytest.raises(RpcRefused) as refused:
        channel_for(fake, registry, ticket).open()
    assert refused.value.reason == "frame"

    fake2 = child_at(root)
    script_open(fake2.stdout)
    channel = channel_for(fake2, registry, ticket)
    channel.open()
    frame = callback()
    frame["unexpected"] = "ignored"
    fake2.stdout.push(frame)
    with pytest.raises(RpcRefused) as refused2:
        channel.serve_one(echo)
    assert refused2.value.reason == "frame"


def test_unknown_response_id_breaks_correlation(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    fake.stdout.push(
        {"type": "response", "id": "bogus", "success": True, "data": {"protocolVersion": 2}}
    )
    with pytest.raises(RpcRefused) as refused:
        channel_for(fake, registry, ticket).open()
    assert refused.value.reason == "correlation"


def test_replayed_call_id_is_refused(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    script_open(fake.stdout)
    channel.open()
    fake.stdout.push(callback())
    assert channel.serve_one(echo).outcome == "answered"
    fake.stdout.push(callback())
    with pytest.raises(RpcRefused) as refused:
        channel.serve_one(echo)
    assert refused.value.reason == "correlation"
    assert len(results(fake.stdin)) == 1


def test_cancel_answers_once_and_discards_late_handler_result(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    script_open(fake.stdout)
    channel.open()
    release = Event()

    def slow(call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        assert grants.subject == "subject-1"
        release.wait(timeout=5)
        return ToolReply(("late-result",))

    fake.stdout.push(callback())
    fake.stdout.push({"type": "host_tool_cancel", "id": "cancel-1", "targetId": "call-1"})
    served = channel.serve_one(slow)
    release.set()
    assert served.outcome == "cancelled"
    answers = results(fake.stdin)
    assert len(answers) == 1
    assert answers[0].get("isError") is True


def test_disconnect_never_answers_a_pending_call(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    script_open(fake.stdout)
    channel.open()
    release = Event()

    def slow(_call: HostToolCall, _grants: SessionGrantSet) -> ToolReply:
        release.wait(timeout=5)
        return ToolReply(("never-delivered",))

    fake.stdout.push(callback())
    fake.stdout.close()
    with pytest.raises(RpcRefused) as refused:
        channel.serve_one(slow)
    release.set()
    assert refused.value.reason == "closed"
    assert results(fake.stdin) == []
    assert fake.closed is False


def test_dispatch_timeout_answers_error_once(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket, dispatch_timeout=0.2)
    script_open(fake.stdout)
    channel.open()
    release = Event()

    def slow(_call: HostToolCall, _grants: SessionGrantSet) -> ToolReply:
        release.wait(timeout=5)
        return ToolReply(("too-late",))

    fake.stdout.push(callback())
    served = channel.serve_one(slow)
    release.set()
    assert served.outcome == "timed_out"
    answers = results(fake.stdin)
    assert len(answers) == 1
    assert answers[0].get("isError") is True


def test_handler_receives_fresh_grants_not_wire_identity(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    script_open(fake.stdout)
    observation = channel.open()
    seen: list[tuple[str, str]] = []

    def capture(call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
        assert call.arguments == {"message": "hello"}
        seen.append((grants.subject, grants.tenant))
        return ToolReply((grants.tenant,))

    fake.stdout.push(callback())
    served = channel.serve_one(capture)
    assert served.outcome == "answered"
    assert seen == [("subject-1", "tenant-a")]
    assert results(fake.stdin)[0]["result"] == {"content": [{"type": "text", "text": "tenant-a"}]}
    assert "password" not in str(observation).lower()


def test_completed_handler_is_answered_without_another_child_frame(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket, dispatch_timeout=0.5)
    script_open(fake.stdout)
    channel.open()

    fake.stdout.push(callback())
    served = channel.serve_one(echo)

    assert served.outcome == "answered"
    assert served.reply is not None and served.reply.texts == ("host-ok",)
    answers = results(fake.stdin)
    assert answers[0]["result"] == {"content": [{"type": "text", "text": "host-ok"}]}


def test_chunk_reassembly_validates_and_dispatches_callback(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    script_open(fake.stdout)
    channel.open()
    payload = json.dumps(callback()).encode("utf-8")
    half = len(payload) // 2
    for index, part in enumerate((payload[:half], payload[half:])):
        fake.stdout.push(
            {
                "type": "rpc_chunk",
                "chunkId": "rpc-1",
                "index": index,
                "count": 2,
                "byteLength": len(payload),
                "data": base64.b64encode(part).decode("ascii"),
            }
        )
    assert channel.serve_one(echo).outcome == "answered"


def test_interleaved_chunks_fail_closed(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    script_open(fake.stdout)
    channel.open()
    payload = json.dumps(callback()).encode("utf-8")
    fake.stdout.push(
        {
            "type": "rpc_chunk",
            "chunkId": "rpc-1",
            "index": 0,
            "count": 2,
            "byteLength": len(payload),
            "data": base64.b64encode(payload[:10]).decode("ascii"),
        }
    )
    fake.stdout.push(
        {
            "type": "rpc_chunk",
            "chunkId": "rpc-2",
            "index": 0,
            "count": 2,
            "byteLength": len(payload),
            "data": base64.b64encode(payload[:10]).decode("ascii"),
        }
    )
    with pytest.raises(RpcRefused) as refused:
        channel.serve_one(echo)
    assert refused.value.reason == "frame"


def test_oversized_physical_frame_fails_closed(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    fake.observation = LaunchObservation(
        version=OBSERVATION.version,
        protocol_version=1,
        supported_protocol_versions=(1, 2),
        max_frame_bytes=64,
        max_reassembled_frame_bytes=1024,
        tool_names=OBSERVATION.tool_names,
        provider_credential_channel="none",
        session_persistence="none",
        handle_policy="pipes_only",
    )
    fake.stdout.raw(json.dumps({"type": "response", "id": "x" * 100}) + "\n")
    with pytest.raises(RpcRefused) as refused:
        channel_for(fake, registry, ticket).open()
    assert refused.value.reason in ("limit", "frame")


def test_close_marks_channel_unusable(root: Path) -> None:
    _, registry, ticket = bind(root)
    fake = child_at(root)
    channel = channel_for(fake, registry, ticket)
    channel.close()
    assert fake.closed is True
    with pytest.raises(RpcRefused) as refused:
        channel.open()
    assert refused.value.reason == "protocol"
