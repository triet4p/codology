"""Session-bound local RPC channel over a pinned OMP child's stdio.

This module owns the protocol after :func:`codology.host.launcher.launch_child`
hands off a live child. It negotiates protocol v2, replaces the launch probe's
host-tool set with an explicit non-business allowlist, and serves callbacks on
the child's own pipes. Every callback is reauthorized through the H05 session
registry immediately before its handler runs; grants come from that check and
never from the agent's arguments.

Frames are read only from the child's stdout and written only to its stdin.
There is no path to inject a callback, to name a principal, tenant, permission
or storage handle in a tool argument, or to answer a call twice. Oversized
frames, malformed or duplicate JSON keys, interleaved chunk sequences, unknown
correlation ids, late cancels, disconnect and deadline misses all fail closed.

This is not an OS sandbox, a business gate or an authentication decision. It
uses the trusted parent's session binding and says nothing about a process
running under the same account. No model, provider or credential value is
stored, exported or placed in an observation.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from queue import Empty, Queue
from typing import Literal, TextIO, cast, final
from uuid import uuid4

from codology.host.authority.session import (
    HostSession,
    SessionGrantSet,
    SessionRefused,
    SessionRegistry,
)
from codology.host.launcher import (
    PROBE_TOOL_NAME,
    OmpChild,
)

DEFAULT_CALL_TIMEOUT_SECONDS = 30.0
DEFAULT_DISPATCH_TIMEOUT_SECONDS = 30.0
_DISPATCH_POLL_SECONDS = 0.05
MAX_ARGUMENT_BYTES = 64 * 1024
MAX_RESULT_BYTES = 64 * 1024
MAX_FRAME_QUEUE_DEPTH = 16
MAX_CHUNK_COUNT = 4096
MAX_IDENTIFIER_LENGTH = 256

_TOOL_NAME = re.compile(r"[a-z][a-z0-9_-]*\Z")

RpcReason = Literal[
    "protocol",
    "frame",
    "limit",
    "correlation",
    "session",
    "tool",
    "cancel",
    "closed",
    "timeout",
    "config",
]


class RpcRefused(Exception):
    """A uniform refusal; ``reason`` belongs to the protected host audit only."""

    def __init__(self, reason: RpcReason) -> None:
        super().__init__("session-bound RPC call refused")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class HostToolDefinition:
    """One strictly shaped non-business tool the agent may ask the host to run."""

    name: str
    description: str
    parameters: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class RpcObservation:
    """Non-secret facts observed while binding the channel, for host audit."""

    protocol_version: int
    registered_tools: tuple[str, ...]
    observed_tools: tuple[str, ...]
    max_frame_bytes: int
    max_reassembled_bytes: int
    subject: str
    tenant: str


@dataclass(frozen=True, slots=True)
class HostToolCall:
    """The wire correlation of one accepted callback; never an identity source."""

    id: str
    tool_call_id: str
    tool_name: str
    arguments: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class ToolReply:
    """The minimal text a handler may return to the agent."""

    texts: tuple[str, ...]
    is_error: bool = False


@dataclass(frozen=True, slots=True)
class ServedCall:
    """Non-secret outcome of one served callback."""

    call: HostToolCall
    outcome: Literal["answered", "cancelled", "timed_out", "refused"]
    reply: ToolReply | None = None


@dataclass(slots=True)
class _Pending:
    call: HostToolCall
    cancelled: bool = False
    responded: bool = False


def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise RpcRefused("frame")
        result[key] = value
    return result


def _identifier(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_IDENTIFIER_LENGTH
        or value != value.strip()
        or any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)
    ):
        raise RpcRefused("frame")
    return value


def _bounded_int(value: object, maximum: int, *, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= maximum:
        raise RpcRefused("frame")
    return value


def _json_bytes(value: object) -> int:
    try:
        return len(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError, UnicodeEncodeError):
        raise RpcRefused("frame") from None


class _ChunkState:
    def __init__(self, count: int, byte_length: int) -> None:
        self.count = count
        self.byte_length = byte_length
        self.parts: dict[int, str] = {}


class _FrameSource:
    """One bounded reader thread; strict JSON and validated v2 reassembly."""

    def __init__(self, stream: TextIO, max_frame_bytes: int, max_reassembled_bytes: int) -> None:
        self._stream = stream
        self._max_frame = max_frame_bytes
        self._max_reassembled = max_reassembled_bytes
        self._lines: Queue[str | None] = Queue(maxsize=MAX_FRAME_QUEUE_DEPTH)
        self._chunks: dict[str, _ChunkState] = {}
        self._active: str | None = None
        self._eof = False
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        try:
            while True:
                line = self._stream.readline(self._max_frame + 2)
                self._lines.put(line or None)
                if not line:
                    return
        except (OSError, ValueError):
            self._lines.put(None)

    def _line(self, deadline: float) -> str:
        if self._eof:
            raise RpcRefused("closed")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RpcRefused("timeout")
        try:
            line = self._lines.get(timeout=remaining)
        except Empty:
            raise RpcRefused("timeout") from None
        if line is None:
            self._eof = True
            raise RpcRefused("closed")
        if not line.endswith("\n") or len(line) > self._max_frame + 1:
            raise RpcRefused("limit")
        return line

    def next(self, deadline: float) -> dict[str, object]:
        while True:
            try:
                parsed = json.loads(self._line(deadline), object_pairs_hook=_reject_duplicate_keys)
            except RpcRefused:
                raise
            except (ValueError, UnicodeDecodeError):
                raise RpcRefused("frame") from None
            if not isinstance(parsed, dict):
                raise RpcRefused("frame")
            frame = cast(dict[str, object], parsed)
            if frame.get("type") != "rpc_chunk":
                if self._active is not None:
                    raise RpcRefused("frame")
                return frame
            complete = self._chunk(frame)
            if complete is not None:
                return complete

    def _chunk(self, frame: Mapping[str, object]) -> dict[str, object] | None:
        chunk_id = _identifier(frame.get("chunkId"))
        if self._active is not None and self._active != chunk_id:
            raise RpcRefused("frame")
        self._active = chunk_id
        count = _bounded_int(frame.get("count"), MAX_CHUNK_COUNT, minimum=1)
        byte_length = _bounded_int(frame.get("byteLength"), self._max_reassembled, minimum=1)
        index = _bounded_int(frame.get("index"), count - 1)
        data = frame.get("data")
        if not isinstance(data, str):
            raise RpcRefused("frame")
        state = self._chunks.get(chunk_id)
        if state is None:
            state = _ChunkState(count, byte_length)
            self._chunks[chunk_id] = state
        if state.count != count or state.byte_length != byte_length:
            raise RpcRefused("frame")
        if index in state.parts:
            raise RpcRefused("frame")
        state.parts[index] = data
        if sum(len(part) for part in state.parts.values()) > (4 * self._max_reassembled // 3) + 8:
            raise RpcRefused("limit")
        if len(state.parts) < count:
            return None
        try:
            raw = b"".join(base64.b64decode(state.parts[i], validate=True) for i in range(count))
        except (binascii.Error, ValueError):
            raise RpcRefused("frame") from None
        self._chunks.pop(chunk_id, None)
        self._active = None
        if len(raw) != byte_length or len(raw) > self._max_reassembled:
            raise RpcRefused("limit")
        try:
            parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)
        except (ValueError, UnicodeDecodeError):
            raise RpcRefused("frame") from None
        if not isinstance(parsed, dict):
            raise RpcRefused("frame")
        return cast(dict[str, object], parsed)


def _definition(tool: object) -> HostToolDefinition:
    if not isinstance(tool, HostToolDefinition):
        raise RpcRefused("config")
    name = cast(object, tool.name)
    if not isinstance(name, str) or _TOOL_NAME.fullmatch(name) is None or name == PROBE_TOOL_NAME:
        raise RpcRefused("config")
    description = cast(object, tool.description)
    if not isinstance(description, str) or not description or len(description) > 1024:
        raise RpcRefused("config")
    schema: Mapping[str, object] = tool.parameters
    if schema.get("type") != "object" or schema.get("additionalProperties") is not False:
        raise RpcRefused("config")
    raw_properties = cast(object, schema.get("properties"))
    if not isinstance(raw_properties, Mapping) or not raw_properties:
        raise RpcRefused("config")
    properties = cast(Mapping[str, object], raw_properties)
    for key in properties:
        if not key or _identifier(key) != key:
            raise RpcRefused("config")
    return tool


@final
class HostRpcChannel:
    """One session-bound channel on one launcher; no ambient or wire identity."""

    def __init__(
        self,
        child: OmpChild,
        registry: SessionRegistry,
        ticket: HostSession,
        tools: Sequence[HostToolDefinition],
        *,
        clock: Callable[[], float] = time.monotonic,
        call_timeout: float = DEFAULT_CALL_TIMEOUT_SECONDS,
        dispatch_timeout: float = DEFAULT_DISPATCH_TIMEOUT_SECONDS,
    ) -> None:
        if not isinstance(cast(object, tools), Sequence) or isinstance(tools, (str, bytes)):
            raise RpcRefused("config")
        definitions = tuple(_definition(tool) for tool in tools)
        names = tuple(tool.name for tool in definitions)
        if not names or len(set(names)) != len(names):
            raise RpcRefused("config")
        for value in (call_timeout, dispatch_timeout):
            candidate = cast(object, value)
            if (
                not isinstance(candidate, (int, float))
                or isinstance(candidate, bool)
                or not 0 < value <= 300
            ):
                raise RpcRefused("config")
        observed = child.observation
        if (
            observed.protocol_version != 1
            or 2 not in observed.supported_protocol_versions
            or observed.handle_policy != "pipes_only"
            or observed.session_persistence != "none"
        ):
            raise RpcRefused("protocol")
        self._child = child
        self._registry = registry
        self._ticket = ticket
        self._tools = definitions
        self._names = set(names)
        self._clock = clock
        self._call_timeout = float(call_timeout)
        self._dispatch_timeout = float(dispatch_timeout)
        self._source: _FrameSource | None = None
        self._issued: set[str] = set()
        self._seen: set[str] = set()
        self._opened = False
        self._unusable = False
        self._busy = False

    def _now(self) -> float:
        try:
            now = float(self._clock())
        except (TypeError, ValueError, OverflowError):
            raise RpcRefused("config") from None
        if not now == now or now in (float("inf"), float("-inf")):
            raise RpcRefused("config")
        return now

    def _authorize(self) -> SessionGrantSet:
        try:
            return self._registry.authorize(
                self._ticket, child=self._child.child_id, channel=self._child.channel_id
            )
        except SessionRefused:
            raise RpcRefused("session") from None

    @staticmethod
    def _wire_tool(tool: HostToolDefinition) -> dict[str, object]:
        return {
            "name": tool.name,
            "description": tool.description,
            "parameters": dict(tool.parameters),
        }

    def open(self) -> RpcObservation:
        """Authorize, negotiate v2, register the allowlist and observe the result."""
        if self._opened or self._unusable:
            raise RpcRefused("protocol")
        grants = self._authorize()
        self._child.drain_pending_frames()
        observed = self._child.observation
        stdout = self._child.process.stdout
        if stdout is None:
            raise RpcRefused("closed")
        self._source = _FrameSource(
            cast(TextIO, stdout), observed.max_frame_bytes, observed.max_reassembled_frame_bytes
        )
        negotiated = self._request(
            "host-rpc-negotiate", {"type": "negotiate_protocol", "protocolVersion": 2}
        )
        if negotiated.get("protocolVersion", 2) != 2:
            raise RpcRefused("protocol")
        registered = self._request(
            "host-rpc-register",
            {"type": "set_host_tools", "tools": [self._wire_tool(tool) for tool in self._tools]},
        )
        raw_names = cast(object, registered.get("toolNames"))
        if not isinstance(raw_names, list):
            raise RpcRefused("config")
        reported: set[str] = set()
        for raw in cast(list[object], raw_names):
            if not isinstance(raw, str) or raw in reported:
                raise RpcRefused("config")
            reported.add(raw)
        if reported != self._names:
            raise RpcRefused("config")
        state = self._request("host-rpc-state", {"type": "get_state"})
        raw_tools = state.get("dumpTools")
        if not isinstance(raw_tools, list):
            raise RpcRefused("config")
        names: list[str] = []
        for raw in cast(list[object], raw_tools):
            if not isinstance(raw, Mapping):
                raise RpcRefused("config")
            name = cast(Mapping[str, object], raw).get("name")
            if not isinstance(name, str):
                raise RpcRefused("config")
            names.append(name)
        expected = self._names | (set(observed.tool_names) - {PROBE_TOOL_NAME})
        if set(names) != expected or "sessionFile" in state:
            raise RpcRefused("config")
        self._opened = True
        return RpcObservation(
            protocol_version=2,
            registered_tools=tuple(sorted(self._names)),
            observed_tools=tuple(sorted(names)),
            max_frame_bytes=observed.max_frame_bytes,
            max_reassembled_bytes=observed.max_reassembled_frame_bytes,
            subject=grants.subject,
            tenant=grants.tenant,
        )

    def _send(self, frame: Mapping[str, object]) -> None:
        stdin = self._child.process.stdin
        if stdin is None:
            raise RpcRefused("closed")
        try:
            stdin.write(json.dumps(dict(frame)) + "\n")
            stdin.flush()
        except (OSError, TypeError, ValueError):
            raise RpcRefused("closed") from None

    def _request(self, request_id: str, command: Mapping[str, object]) -> dict[str, object]:
        _identifier(request_id)
        if request_id in self._issued:
            raise RpcRefused("correlation")
        self._issued.add(request_id)
        self._send({"id": request_id, **command})
        deadline = self._now() + self._call_timeout
        assert self._source is not None
        while True:
            frame = self._source.next(deadline)
            self._observe(frame)
            if frame.get("type") == "response" and frame.get("id") == request_id:
                if frame.get("success") is not True:
                    raise RpcRefused("config")
                data = frame.get("data", {})
                return cast(dict[str, object], data) if isinstance(data, dict) else {}

    def _observe(self, frame: Mapping[str, object]) -> None:
        kind = frame.get("type")
        if kind == "ready":
            raise RpcRefused("protocol")
        if kind == "response":
            response_id = frame.get("id")
            if (
                not isinstance(response_id, str)
                or response_id not in self._issued
                or response_id in self._seen
            ):
                raise RpcRefused("correlation")
            self._seen.add(response_id)
        if kind in ("host_tool_call", "host_tool_cancel"):
            raise RpcRefused("protocol")

    def _call(self, frame: Mapping[str, object]) -> HostToolCall:
        if set(frame) != {"type", "id", "toolCallId", "toolName", "arguments"}:
            raise RpcRefused("frame")
        call_id = _identifier(frame.get("id"))
        tool_call_id = _identifier(frame.get("toolCallId"))
        tool_name = _identifier(frame.get("toolName"))
        if call_id in self._seen:
            raise RpcRefused("correlation")
        self._seen.add(call_id)
        if tool_name not in self._names:
            raise RpcRefused("tool")
        raw_arguments = frame["arguments"]
        if not isinstance(raw_arguments, Mapping):
            raise RpcRefused("frame")
        arguments = cast(Mapping[str, object], raw_arguments)
        definition = next(tool for tool in self._tools if tool.name == tool_name)
        properties = cast(Mapping[str, object], definition.parameters["properties"])
        if any(key not in properties for key in arguments):
            raise RpcRefused("tool")
        if _json_bytes(arguments) > MAX_ARGUMENT_BYTES:
            raise RpcRefused("limit")
        return HostToolCall(
            id=call_id,
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            arguments=arguments,
        )

    def _respond(self, pending: _Pending, reply: ToolReply) -> ToolReply:
        if pending.responded:
            return reply
        result: dict[str, object] = {
            "type": "host_tool_result",
            "id": pending.call.id,
            "result": {"content": [{"type": "text", "text": text} for text in reply.texts if text]},
        }
        if reply.is_error:
            result["isError"] = True
        content = cast(dict[str, object], result["result"])["content"]
        too_large = _json_bytes(result) > min(
            MAX_RESULT_BYTES, self._child.observation.max_frame_bytes
        )
        if not content or too_large:
            reply = ToolReply(("tool result refused",), is_error=True)
            result = {
                "type": "host_tool_result",
                "id": pending.call.id,
                "result": {"content": [{"type": "text", "text": "tool result refused"}]},
                "isError": True,
            }
        self._send(result)
        pending.responded = True
        return reply

    def prompt(self, message: str) -> str:
        """Issue one trusted launcher prompt; its response id is correlated."""
        if not self._opened or self._unusable or self._busy:
            raise RpcRefused("protocol")
        text = cast(object, message)
        if not isinstance(text, str) or not text or len(text) > 4096:
            raise RpcRefused("config")
        request_id = "host-rpc-prompt-" + uuid4().hex
        self._issued.add(request_id)
        self._send({"id": request_id, "type": "prompt", "message": message})
        return request_id

    def _host_response(self, frame: Mapping[str, object]) -> None:
        if frame.get("type") != "response":
            return
        response_id = frame.get("id")
        if (
            not isinstance(response_id, str)
            or response_id not in self._issued
            or response_id in self._seen
        ):
            raise RpcRefused("correlation")
        self._seen.add(response_id)

    def serve_one(
        self, handler: Callable[[HostToolCall, SessionGrantSet], ToolReply]
    ) -> ServedCall:
        """Serve at most one callback; reauthorize before invoking its handler."""
        if not self._opened or self._unusable or self._busy:
            raise RpcRefused("protocol")
        assert self._source is not None
        deadline = self._now() + self._call_timeout
        call: HostToolCall | None = None
        while call is None:
            frame = self._source.next(deadline)
            kind = frame.get("type")
            if kind == "ready":
                raise RpcRefused("protocol")
            self._host_response(frame)
            if kind == "host_tool_call":
                call = self._call(frame)
        try:
            grants = self._authorize()
        except RpcRefused as refused:
            if refused.reason != "session":
                raise
            pending = _Pending(call)
            sent = self._respond(pending, ToolReply(("tool unavailable",), is_error=True))
            self._unusable = True
            return ServedCall(call, "refused", sent)
        pending = _Pending(call)
        self._busy = True
        box: dict[str, ToolReply] = {}

        def work() -> None:
            try:
                box["reply"] = handler(call, grants)
            except Exception:
                box["reply"] = ToolReply(("tool failed",), is_error=True)

        threading.Thread(target=work, daemon=True).start()
        dispatch_deadline = self._now() + self._dispatch_timeout
        outcome: Literal["answered", "cancelled", "timed_out"] = "timed_out"
        sent: ToolReply | None = None
        try:
            while True:
                if pending.cancelled:
                    sent = self._respond(pending, ToolReply(("tool cancelled",), is_error=True))
                    outcome = "cancelled"
                    break
                if "reply" in box:
                    sent = self._respond(pending, box["reply"])
                    outcome = "answered"
                    break
                if self._now() >= dispatch_deadline:
                    sent = self._respond(pending, ToolReply(("tool timed out",), is_error=True))
                    outcome = "timed_out"
                    break
                try:
                    poll_deadline = min(dispatch_deadline, self._now() + _DISPATCH_POLL_SECONDS)
                    frame = self._source.next(poll_deadline)
                except RpcRefused as refused:
                    if refused.reason != "timeout":
                        raise
                    if self._now() >= dispatch_deadline:
                        sent = self._respond(pending, ToolReply(("tool timed out",), is_error=True))
                        outcome = "timed_out"
                        break
                    continue
                kind = frame.get("type")
                if kind == "ready":
                    raise RpcRefused("protocol")
                self._host_response(frame)
                if kind == "host_tool_call":
                    raise RpcRefused("limit")
                if (
                    kind == "host_tool_cancel"
                    and set(frame) == {"type", "id", "targetId"}
                    and frame.get("targetId") == call.id
                ):
                    _identifier(frame.get("id"))
                    pending.cancelled = True
        finally:
            self._busy = False
        return ServedCall(call, outcome, sent)

    def close(self) -> None:
        """Disconnect: pending calls are never silently answered with success."""
        self._unusable = True
        self._child.close()


__all__ = [
    "DEFAULT_CALL_TIMEOUT_SECONDS",
    "DEFAULT_DISPATCH_TIMEOUT_SECONDS",
    "HostRpcChannel",
    "HostToolCall",
    "HostToolDefinition",
    "MAX_ARGUMENT_BYTES",
    "MAX_RESULT_BYTES",
    "RpcObservation",
    "RpcRefused",
    "RpcReason",
    "ServedCall",
    "ToolReply",
]
