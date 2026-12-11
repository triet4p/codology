"""Pinned OMP child launch behind a minimized, observable host boundary.

The launcher starts the operator-pinned OMP build as a JSONL stdio child. It
passes only an allowlisted environment, dedicated empty working directory and
three pipes; it never uses a shell, forwards inherited handles, supplies a
database DSN or exposes the authority/business stores through arguments. Child
JSONL is decoded explicitly as UTF-8 with strict errors, independent of the
parent process locale.

Effective configuration is observed from the child itself: the RPC ready frame
and a narrow ``get_state`` probe must show the expected protocol limits and
exactly the declared host tool surface. A mismatch closes the child and refuses
the launch; there is no fallback path that uses more tools or a wider
environment.

This is not an OS sandbox. OMP and its ``ctx`` run under the same OS account as
the parent. Same UID/SID access, process memory and any file readable by that
account remain outside the guarantee. A profile that asks for stronger
isolation is refused, and no provider, business or admin identity is derived
from the child.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from typing import Literal, TextIO, cast

PINNED_VERSION = "omp/19.4.11"
PROBE_TOOL_NAME = "host_launch_probe"

_MAX_FRAME_BYTES = 1024 * 1024
_MAX_PENDING_FRAMES = 16
_PROBE_TIMEOUT_SECONDS = 20.0
_PROBE_REQUEST_TIMEOUT_FRAMES = 12
_VERSION_TIMEOUT_SECONDS = 20.0
_CLOSE_TIMEOUT_SECONDS = 5.0
_MAX_CHILD_SECONDS = 86_400
_MAX_REASSEMBLED_BYTES = 64 * 1024 * 1024
_CHILD_ENCODING = "utf-8"

_BASE_ENV_KEYS: tuple[str, ...] = (
    ("PATH", "SystemRoot", "TEMP", "TMP") if os.name == "nt" else ("PATH", "HOME", "TMPDIR")
)
_PROVIDER_ENV_KEYS: tuple[str, ...] = (
    ("USERPROFILE", "APPDATA", "LOCALAPPDATA") if os.name == "nt" else ()
)
_SECRET_NAME_MARKERS: tuple[str, ...] = (
    "DSN",
    "DATABASE_URL",
    "DB_PASSWORD",
    "PGPASSWORD",
    "SECRET",
    "TOKEN",
    "API_KEY",
    "PASSWORD",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "AUTH",
)

LaunchReason = Literal[
    "isolation_unsupported",
    "profile",
    "business_access",
    "secret_access",
    "workspace",
    "executable",
    "env",
    "version",
    "protocol",
    "config",
]


class LaunchRefused(Exception):
    """A uniform refusal; ``reason`` belongs to the protected host audit only."""

    def __init__(self, reason: LaunchReason) -> None:
        super().__init__("OMP child launch refused")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class LaunchProfile:
    """Operator-selected launch boundary; all access claims must be explicit.

    ``provider_credentials='omp_profile'`` is an explicit opt-in to the child
    reading OMP's own provider credential store via the normal home-directory
    variables. It is needed for a real model turn in later host tasks, but it
    is a secret channel and it is not isolation. ``'none'`` is the default and
    removes those variables from the child environment.
    """

    workspace: Path
    child_id: str
    channel_id: str
    executable: str = "omp"
    isolation: str = "trusted_local_same_uid"
    business_data_access: str = "none"
    secret_access: str = "none"
    provider_credentials: Literal["omp_profile", "none"] = "none"
    built_in_tools: tuple[str, ...] = ()
    max_child_seconds: int = 3600


@dataclass(frozen=True, slots=True)
class LaunchObservation:
    """Non-secret facts observed from the running child before handoff."""

    version: str
    protocol_version: int
    supported_protocol_versions: tuple[int, ...]
    max_frame_bytes: int
    max_reassembled_frame_bytes: int
    tool_names: tuple[str, ...]
    provider_credential_channel: Literal["omp_profile", "none"]
    session_persistence: Literal["none"]
    handle_policy: Literal["pipes_only"]


@dataclass(slots=True)
class OmpChild:
    """A running pinned child; H07 owns the RPC protocol after this probe."""

    process: subprocess.Popen[str]
    child_id: str
    channel_id: str
    observation: LaunchObservation
    env_keys: tuple[str, ...]
    workspace: Path
    argv: tuple[str, ...]
    pending_frames: list[dict[str, object]]
    _closed: bool = field(default=False, init=False, repr=False)

    @property
    def pid(self) -> int:
        return self.process.pid

    def drain_pending_frames(self) -> list[dict[str, object]]:
        """Return startup frames read during the launch probe, in order."""
        frames = list(self.pending_frames)
        self.pending_frames.clear()
        return frames

    def close(self) -> None:
        """Close stdin, then wait briefly and kill only if the child ignores it."""
        if self._closed:
            return
        self._closed = True
        stdin = self.process.stdin
        if stdin is not None and not stdin.closed:
            with contextlib.suppress(OSError):
                stdin.close()
        try:
            self.process.wait(timeout=_CLOSE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=_CLOSE_TIMEOUT_SECONDS)

    def __enter__(self) -> OmpChild:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def _identifier(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 256
        or value != value.strip()
        or any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)
    ):
        raise LaunchRefused("profile")
    return value


def _validate_profile(profile: object, environ: Mapping[str, str]) -> LaunchProfile:
    if not isinstance(profile, LaunchProfile):
        raise LaunchRefused("profile")
    _identifier(profile.child_id)
    _identifier(profile.channel_id)
    if profile.isolation != "trusted_local_same_uid":
        raise LaunchRefused("isolation_unsupported")
    if profile.business_data_access != "none":
        raise LaunchRefused("business_access")
    if profile.secret_access != "none":
        raise LaunchRefused("secret_access")
    if profile.provider_credentials not in ("none", "omp_profile"):
        raise LaunchRefused("profile")
    executable = cast(object, profile.executable)
    max_seconds = cast(object, profile.max_child_seconds)
    tools = cast(object, profile.built_in_tools)
    workspace = cast(object, profile.workspace)
    environment = cast(object, environ)
    if not isinstance(executable, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", executable):
        raise LaunchRefused("executable")
    if (
        not isinstance(max_seconds, int)
        or isinstance(max_seconds, bool)
        or not 1 <= max_seconds <= _MAX_CHILD_SECONDS
    ):
        raise LaunchRefused("profile")
    if not isinstance(tools, tuple):
        raise LaunchRefused("profile")
    for raw_tool in cast(tuple[object, ...], tools):
        if not isinstance(raw_tool, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", raw_tool):
            raise LaunchRefused("profile")
    if not isinstance(workspace, Path) or not workspace.is_absolute():
        raise LaunchRefused("workspace")
    try:
        if not workspace.is_dir() or any(workspace.iterdir()):
            raise LaunchRefused("workspace")
    except OSError:
        raise LaunchRefused("workspace") from None
    if not isinstance(environment, Mapping):
        raise LaunchRefused("env")
    return profile


def _child_environment(profile: LaunchProfile, environ: Mapping[str, str]) -> dict[str, str]:
    keys = list(_BASE_ENV_KEYS)
    if profile.provider_credentials == "omp_profile":
        keys.extend(_PROVIDER_ENV_KEYS)
    env: dict[str, str] = {}
    for key in keys:
        marker = next((m for m in _SECRET_NAME_MARKERS if m in key.upper()), None)
        if marker is not None:
            raise LaunchRefused("env")
        value = environ.get(key)
        if isinstance(value, str):
            env[key] = value
    return env


def _command_line(executable: str, profile: LaunchProfile) -> tuple[str, ...]:
    return (
        executable,
        "--mode",
        "rpc",
        "--no-ui",
        "--no-tools",
        "--tools=" + ",".join(profile.built_in_tools),
        "--no-extensions",
        "--no-skills",
        "--no-rules",
        "--no-context-files",
        "--no-lsp",
        "--no-pty",
        "--no-session",
        "--cwd",
        str(profile.workspace),
        "--max-time",
        str(profile.max_child_seconds),
    )


def _probe_version(executable: str, env: Mapping[str, str], workspace: Path) -> str:
    try:
        result = subprocess.run(
            [executable, "--version"],
            env=dict(env),
            cwd=workspace,
            capture_output=True,
            text=True,
            encoding=_CHILD_ENCODING,
            errors="strict",
            timeout=_VERSION_TIMEOUT_SECONDS,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise LaunchRefused("version") from None
    if result.returncode != 0 or result.stdout.strip() != PINNED_VERSION:
        raise LaunchRefused("version")
    return PINNED_VERSION


def _read_frame(stream: TextIO) -> dict[str, object]:
    queue: Queue[str | None] = Queue(maxsize=1)

    def worker() -> None:
        try:
            queue.put(stream.readline(_MAX_FRAME_BYTES + 1))
        except (OSError, ValueError):
            queue.put(None)

    Thread(target=worker, daemon=True).start()
    try:
        line = queue.get(timeout=_PROBE_TIMEOUT_SECONDS)
    except Empty:
        raise LaunchRefused("protocol") from None
    if not line or not line.endswith("\n") or len(line) > _MAX_FRAME_BYTES:
        raise LaunchRefused("protocol")
    try:
        frame = json.loads(line)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise LaunchRefused("protocol") from None
    if not isinstance(frame, dict):
        raise LaunchRefused("protocol")
    return cast(dict[str, object], frame)


def _write_command(process: subprocess.Popen[str], command: Mapping[str, object]) -> None:
    stdin = process.stdin
    if stdin is None:
        raise LaunchRefused("protocol")
    try:
        stdin.write(json.dumps(dict(command)) + "\n")
        stdin.flush()
    except (OSError, TypeError, ValueError):
        raise LaunchRefused("protocol") from None


def _positive_int(value: object, maximum: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= maximum:
        raise LaunchRefused("config")
    return value


def _await_response(
    process: subprocess.Popen[str],
    request_id: str,
    pending: list[dict[str, object]],
) -> dict[str, object]:
    for _ in range(_PROBE_REQUEST_TIMEOUT_FRAMES):
        frame = _read_frame(process.stdout)  # type: ignore[arg-type]
        if frame.get("id") == request_id and frame.get("type") == "response":
            if frame.get("success") is not True:
                raise LaunchRefused("config")
            data = frame.get("data", {})
            return cast(dict[str, object], data) if isinstance(data, dict) else {}
        if frame.get("type") == "ready":
            raise LaunchRefused("protocol")
        if len(pending) >= _MAX_PENDING_FRAMES:
            raise LaunchRefused("protocol")
        pending.append(frame)
    raise LaunchRefused("protocol")


def _register_probe_tool(process: subprocess.Popen[str], pending: list[dict[str, object]]) -> None:
    tool: dict[str, object] = {
        "name": PROBE_TOOL_NAME,
        "description": "Return a fixed harmless token used only at launch.",
        "parameters": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    }
    command: dict[str, object] = {
        "id": "launch-host-tools",
        "type": "set_host_tools",
        "tools": [tool],
    }
    _write_command(process, command)
    _await_response(process, "launch-host-tools", pending)


def _observed_tool_names(state: Mapping[str, object]) -> tuple[str, ...]:
    raw_tools = state.get("dumpTools")
    if not isinstance(raw_tools, list):
        raise LaunchRefused("config")
    names: list[str] = []
    for raw in cast(list[object], raw_tools):
        if not isinstance(raw, dict):
            raise LaunchRefused("config")
        item = cast(dict[str, object], raw)
        name = item.get("name")
        if not isinstance(name, str):
            raise LaunchRefused("config")
        names.append(name)
    return tuple(sorted(names))


def _observe_configuration(
    process: subprocess.Popen[str], profile: LaunchProfile, version: str
) -> tuple[LaunchObservation, list[dict[str, object]]]:
    pending: list[dict[str, object]] = []
    ready = _read_frame(process.stdout)  # type: ignore[arg-type]
    if ready.get("type") != "ready":
        raise LaunchRefused("protocol")
    protocol_version = _positive_int(ready.get("protocolVersion"), _MAX_FRAME_BYTES)
    raw_supported = ready.get("supportedProtocolVersions")
    if not isinstance(raw_supported, list) or not raw_supported:
        raise LaunchRefused("protocol")
    supported = tuple(
        _positive_int(item, _MAX_FRAME_BYTES) for item in cast(list[object], raw_supported)
    )
    if protocol_version != 1 or 2 not in supported:
        raise LaunchRefused("config")
    max_frame = _positive_int(ready.get("maxFrameBytes"), _MAX_FRAME_BYTES)
    max_reassembled = _positive_int(ready.get("maxReassembledFrameBytes"), _MAX_REASSEMBLED_BYTES)

    _register_probe_tool(process, pending)
    _write_command(process, {"id": "launch-state", "type": "get_state"})
    for _ in range(_PROBE_REQUEST_TIMEOUT_FRAMES):
        frame = _read_frame(process.stdout)  # type: ignore[arg-type]
        if frame.get("id") != "launch-state" or frame.get("type") != "response":
            if len(pending) >= _MAX_PENDING_FRAMES:
                raise LaunchRefused("protocol")
            pending.append(frame)
            continue
        if frame.get("success") is not True:
            raise LaunchRefused("config")
        state = frame.get("data", {})
        if not isinstance(state, dict):
            raise LaunchRefused("config")
        observed_state = cast(dict[str, object], state)
        expected = {PROBE_TOOL_NAME, *profile.built_in_tools}
        tools = _observed_tool_names(observed_state)
        if set(tools) != expected or "sessionFile" in observed_state:
            raise LaunchRefused("config")
        observation = LaunchObservation(
            version=version,
            protocol_version=protocol_version,
            supported_protocol_versions=supported,
            max_frame_bytes=max_frame,
            max_reassembled_frame_bytes=max_reassembled,
            tool_names=tools,
            provider_credential_channel=profile.provider_credentials,
            session_persistence="none",
            handle_policy="pipes_only",
        )
        return observation, pending
    raise LaunchRefused("protocol")


def _terminate(process: subprocess.Popen[str]) -> None:
    if process.stdin is not None and not process.stdin.closed:
        with contextlib.suppress(OSError):
            process.stdin.close()
    try:
        process.wait(timeout=_CLOSE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=_CLOSE_TIMEOUT_SECONDS)


def launch_child(profile: LaunchProfile, *, environ: Mapping[str, str] | None = None) -> OmpChild:
    """Launch one pinned OMP child or fail closed before returning a handle.

    The returned child has live JSONL pipes with the launch probe's unsolicited
    startup frames available through :meth:`OmpChild.drain_pending_frames`.
    Later RPC commands, host-tool callbacks and cancellation belong to H07.
    """
    parent_env = os.environ if environ is None else environ
    selected = _validate_profile(profile, parent_env)
    env = _child_environment(selected, parent_env)
    executable = shutil.which(selected.executable, path=env.get("PATH"))
    if executable is None:
        raise LaunchRefused("executable")
    version = _probe_version(executable, env, selected.workspace)
    argv = _command_line(executable, selected)
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=selected.workspace,
            text=True,
            encoding=_CHILD_ENCODING,
            errors="strict",
            bufsize=1,
            close_fds=True,
            shell=False,
        )
    except OSError:
        raise LaunchRefused("executable") from None
    try:
        observation, pending = _observe_configuration(process, selected, version)
    except BaseException:
        _terminate(process)
        raise
    return OmpChild(
        process=process,
        child_id=selected.child_id,
        channel_id=selected.channel_id,
        observation=observation,
        env_keys=tuple(sorted(env)),
        workspace=selected.workspace,
        argv=argv,
        pending_frames=pending,
    )


__all__ = [
    "PINNED_VERSION",
    "PROBE_TOOL_NAME",
    "LaunchObservation",
    "LaunchProfile",
    "LaunchRefused",
    "OmpChild",
    "launch_child",
]
