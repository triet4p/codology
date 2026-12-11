# pyright: reportPrivateUsage=false
"""Tests for the pinned OMP child launch boundary."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Literal, cast

import pytest

from codology.host import launcher as host_launcher
from codology.host.launcher import (
    PINNED_VERSION,
    PROBE_TOOL_NAME,
    LaunchProfile,
    LaunchRefused,
    launch_child,
)


def _profile(
    workspace: Path,
    *,
    child_id: str = "child-1",
    channel_id: str = "pipe-1",
    executable: str = "omp",
    isolation: str = "trusted_local_same_uid",
    business_data_access: str = "none",
    secret_access: str = "none",
    provider_credentials: Literal["omp_profile", "none"] = "none",
    built_in_tools: tuple[str, ...] = (),
    max_child_seconds: int = 3600,
) -> LaunchProfile:
    return LaunchProfile(
        workspace=workspace,
        child_id=child_id,
        channel_id=channel_id,
        executable=executable,
        isolation=isolation,
        business_data_access=business_data_access,
        secret_access=secret_access,
        provider_credentials=provider_credentials,
        built_in_tools=built_in_tools,
        max_child_seconds=max_child_seconds,
    )


def _frame(**values: object) -> dict[str, object]:
    return dict(values)


def _reader(
    frames: list[dict[str, object]],
) -> Callable[[object], dict[str, object]]:
    def read(_stream: object) -> dict[str, object]:
        if not frames:
            raise AssertionError("no probe frames left")
        return frames.pop(0)

    return read


def _write_nothing(*_args: object) -> None:
    return None


def _await_nothing(*_args: object) -> dict[str, object]:
    return {}


def test_profile_rejects_unsupported_isolation_and_access_claims(tmp_path: Path) -> None:
    environ = {"PATH": "/bin"}
    profile = _profile(tmp_path)
    assert host_launcher._validate_profile(profile, environ) is profile

    with pytest.raises(LaunchRefused) as isolation:
        launch_child(_profile(tmp_path, isolation="distinct_os_identity"), environ=environ)
    assert isolation.value.reason == "isolation_unsupported"

    with pytest.raises(LaunchRefused) as business:
        launch_child(_profile(tmp_path, business_data_access="business_sqlite"), environ=environ)
    assert business.value.reason == "business_access"

    with pytest.raises(LaunchRefused) as secret:
        launch_child(_profile(tmp_path, secret_access="operator_vault"), environ=environ)
    assert secret.value.reason == "secret_access"

    (tmp_path / "fixture.txt").write_text("occupied", encoding="utf-8")
    with pytest.raises(LaunchRefused) as workspace:
        launch_child(_profile(tmp_path), environ=environ)
    assert workspace.value.reason == "workspace"


def test_child_environment_and_arguments_drop_secrets(tmp_path: Path) -> None:
    environ = {
        "PATH": "/bin",
        "SystemRoot": "C:/Windows",
        "TEMP": tmp_path.as_posix(),
        "TMP": tmp_path.as_posix(),
        "USERPROFILE": tmp_path.as_posix(),
        "APPDATA": tmp_path.as_posix(),
        "LOCALAPPDATA": tmp_path.as_posix(),
        "OPENAI_API_KEY": "must-not-reach-child",
        "DATABASE_URL": "must-not-reach-child",
        "PGPASSWORD": "must-not-reach-child",
        "CODOLOGY_TEST_POSTGRES_DSN": "must-not-reach-child",
    }
    minimal = host_launcher._child_environment(_profile(tmp_path), environ)
    assert "USERPROFILE" not in minimal
    assert "APPDATA" not in minimal
    assert "LOCALAPPDATA" not in minimal
    assert all("must-not-reach-child" not in value for value in minimal.values())

    with_provider = host_launcher._child_environment(
        _profile(tmp_path, provider_credentials="omp_profile"), environ
    )
    assert "USERPROFILE" in with_provider
    assert all("must-not-reach-child" not in value for value in with_provider.values())

    argv = host_launcher._command_line("omp", _profile(tmp_path, built_in_tools=("read",)))
    assert argv[0] == "omp"
    assert "--mode" in argv and "rpc" in argv
    for flag in (
        "--no-ui",
        "--no-tools",
        "--tools=read",
        "--no-extensions",
        "--no-skills",
        "--no-rules",
        "--no-context-files",
        "--no-lsp",
        "--no-pty",
        "--no-session",
    ):
        assert flag in argv
    assert "--api-key" not in argv
    assert "--auto-approve" not in argv
    assert "--hook" not in argv and "--extension" not in argv


def test_version_pin_rejects_other_builds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    environ = {"PATH": "/bin"}
    profile = _profile(tmp_path)
    env = host_launcher._child_environment(profile, environ)

    def fake_run(*_args: object, **_kwargs: object) -> object:
        return SimpleNamespace(returncode=0, stdout="omp/20.0.0")

    monkeypatch.setattr(host_launcher.subprocess, "run", fake_run)
    with pytest.raises(LaunchRefused) as refused:
        host_launcher._probe_version("omp", env, tmp_path)
    assert refused.value.reason == "version"

    def pinned_run(*_args: object, **_kwargs: object) -> object:
        return SimpleNamespace(returncode=0, stdout=PINNED_VERSION + "\n")

    monkeypatch.setattr(host_launcher.subprocess, "run", pinned_run)
    assert host_launcher._probe_version("omp", env, tmp_path) == PINNED_VERSION


def test_effective_config_probe_fails_closed_on_extra_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames = [
        _frame(
            type="ready",
            protocolVersion=1,
            supportedProtocolVersions=[1, 2],
            maxFrameBytes=1048576,
            maxReassembledFrameBytes=67108864,
        ),
        _frame(id="launch-host-tools", type="response", success=True),
        _frame(
            id="launch-state",
            type="response",
            success=True,
            data={"dumpTools": [{"name": PROBE_TOOL_NAME}, {"name": "bash"}]},
        ),
    ]
    monkeypatch.setattr(host_launcher, "_read_frame", _reader(frames))
    monkeypatch.setattr(host_launcher, "_write_command", _write_nothing)
    process = cast(subprocess.Popen[str], SimpleNamespace(stdout=object()))
    with pytest.raises(LaunchRefused) as refused:
        host_launcher._observe_configuration(process, _profile(tmp_path), PINNED_VERSION)
    assert refused.value.reason == "config"


@pytest.mark.skipif(shutil.which("omp") is None, reason="OMP executable is not installed")
def test_real_omp_child_launch_observes_minimized_configuration(tmp_path: Path) -> None:
    profile = _profile(tmp_path)
    with launch_child(profile) as child:
        observation = child.observation
        assert observation.version == PINNED_VERSION
        assert observation.protocol_version == 1
        assert 2 in observation.supported_protocol_versions
        assert observation.tool_names == (PROBE_TOOL_NAME,)
        assert observation.provider_credential_channel == "none"
        assert observation.session_persistence == "none"
        assert observation.handle_policy == "pipes_only"
        assert child.child_id == "child-1" and child.channel_id == "pipe-1"
        assert child.process.poll() is None
        assert all(
            marker not in key.upper()
            for key in child.env_keys
            for marker in ("DSN", "SECRET", "TOKEN", "API_KEY", "PASSWORD")
        )

        child.drain_pending_frames()
        host_launcher._write_command(child.process, {"id": "caller-1", "type": "get_state"})
        caller_frame: dict[str, object] | None = None
        for _ in range(12):
            frame = host_launcher._read_frame(child.process.stdout)  # type: ignore[arg-type]
            if frame.get("id") == "caller-1":
                caller_frame = frame
                break
        assert caller_frame is not None
        assert caller_frame.get("success") is True

    assert child.process.poll() is not None


def test_launch_probe_preserves_unsolicited_startup_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    startup = _frame(type="available_commands_update", commands=[])
    frames = [
        _frame(
            type="ready",
            protocolVersion=1,
            supportedProtocolVersions=[1, 2],
            maxFrameBytes=1048576,
            maxReassembledFrameBytes=67108864,
        ),
        startup,
        _frame(id="launch-host-tools", type="response", success=True),
        _frame(
            id="launch-state",
            type="response",
            success=True,
            data={"dumpTools": [{"name": PROBE_TOOL_NAME}]},
        ),
    ]
    monkeypatch.setattr(host_launcher, "_read_frame", _reader(frames))
    monkeypatch.setattr(host_launcher, "_write_command", _write_nothing)
    process = cast(subprocess.Popen[str], SimpleNamespace(stdout=object()))
    observation, pending = host_launcher._observe_configuration(
        process, _profile(tmp_path), PINNED_VERSION
    )
    assert observation.tool_names == (PROBE_TOOL_NAME,)
    assert pending == [startup]


def test_probe_tool_schema_is_host_only(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def capture(_process: object, command: dict[str, object]) -> None:
        captured.update(command)

    monkeypatch.setattr(host_launcher, "_write_command", capture)
    monkeypatch.setattr(host_launcher, "_await_response", _await_nothing)
    process = cast(subprocess.Popen[str], SimpleNamespace(stdout=object()))
    host_launcher._register_probe_tool(process, [])
    tools = cast(list[object], captured["tools"])
    assert len(tools) == 1
    assert json.dumps(tools[0], sort_keys=True)
    assert captured.get("type") == "set_host_tools"
    assert os.name in ("nt", "posix")


_UTF8_PROBE_DRIVER = r"""import json
import subprocess
import sys
import time
from pathlib import Path


def emit(frame: dict[str, object]) -> None:
    sys.stdout.buffer.write(json.dumps(frame, ensure_ascii=False).encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


def child(mode: str) -> int:
    if mode == "--version":
        sys.stdout.write("omp/19.4.11\n")
        sys.stdout.flush()
        return 0
    if mode == "invalid":
        ready = (
            b'{"type":"ready","protocolVersion":1,"supportedProtocolVersions":[1,2],'
            b'"maxFrameBytes":1048576,"maxReassembledFrameBytes":67108864}\n'
        )
        sys.stdout.buffer.write(ready + b"\xff\n")
        sys.stdout.buffer.flush()
        for _line in sys.stdin:
            pass
        return 0
    emit(
        {
            "type": "ready",
            "protocolVersion": 1,
            "supportedProtocolVersions": [1, 2],
            "maxFrameBytes": 1048576,
            "maxReassembledFrameBytes": 67108864,
        }
    )
    emit(
        {
            "type": "available_commands_update",
            "commands": [{"name": "probe", "description": "⁂"}],
        }
    )
    for line in sys.stdin:
        request = json.loads(line)
        if request.get("type") == "set_host_tools":
            assert request.get("id") == "launch-host-tools", request.get("id")
            tools = request.get("tools")
            assert isinstance(tools, list) and tools, tools
            assert tools[0].get("name") == "host_launch_probe", tools
            emit(
                {
                    "id": "launch-host-tools",
                    "type": "response",
                    "success": True,
                    "data": {"toolNames": ["host_launch_probe"]},
                }
            )
        elif request.get("type") == "get_state":
            emit(
                {
                    "id": request.get("id"),
                    "type": "response",
                    "success": True,
                    "data": {
                        "dumpTools": [{"name": "host_launch_probe"}],
                        "systemPrompt": ["⁂ Runtime"],
                    },
                }
            )
        else:
            raise SystemExit("unexpected request")
    return 0


if len(sys.argv) > 1 and sys.argv[1] == "--child":
    raise SystemExit(child(sys.argv[2]))

workspace = Path(sys.argv[1])
sys.path.insert(0, sys.argv[2])
import codology.host.launcher as host_launcher
from codology.host.rpc import _FrameSource

mode = "valid"
real_popen = subprocess.Popen
real_run = subprocess.run


def fake_popen(argv, **kwargs):
    del argv
    return real_popen([sys.executable, __file__, "--child", mode], **kwargs)


def fake_run(argv, **kwargs):
    del argv
    subprocess.Popen = real_popen
    try:
        return real_run([sys.executable, __file__, "--child", "--version"], **kwargs)
    finally:
        subprocess.Popen = fake_popen


host_launcher.shutil.which = lambda *args, **kwargs: "omp"
subprocess.Popen = fake_popen
subprocess.run = fake_run
profile = host_launcher.LaunchProfile(
    workspace=workspace, child_id="child-1", channel_id="pipe-1"
)
child_process = host_launcher.launch_child(profile)
pending = child_process.drain_pending_frames()
assert pending and pending[0]["type"] == "available_commands_update", pending
assert "⁂" in pending[0]["commands"][0]["description"], pending
host_launcher._write_command(child_process.process, {"id": "after-launch", "type": "get_state"})
frame = host_launcher._read_frame(child_process.process.stdout)
assert frame["id"] == "after-launch", frame
assert "⁂" in frame["data"]["systemPrompt"][0], frame
source = _FrameSource(
    child_process.process.stdout,
    child_process.observation.max_frame_bytes,
    child_process.observation.max_reassembled_frame_bytes,
)
host_launcher._write_command(child_process.process, {"id": "h07-pipe", "type": "get_state"})
rpc_frame = source.next(time.monotonic() + 5.0)
assert rpc_frame["id"] == "h07-pipe", rpc_frame
assert "⁂" in rpc_frame["data"]["systemPrompt"][0], rpc_frame
child_process.close()
mode = "invalid"
try:
    host_launcher.launch_child(profile)
except host_launcher.LaunchRefused as refused:
    assert refused.reason == "protocol", refused.reason
else:
    raise SystemExit("invalid UTF-8 was accepted")
print("UTF8_PROBE_OK")
"""


def test_launch_pins_utf8_stdio_independent_of_default_encoding(tmp_path: Path) -> None:
    driver = tmp_path / "utf8_probe.py"
    driver.write_text(_UTF8_PROBE_DRIVER, encoding="utf-8")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    repository = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            sys.executable,
            "-X",
            "warn_default_encoding",
            "-W",
            "error::EncodingWarning",
            str(driver),
            str(workspace),
            str(repository),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        cwd=repository,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "UTF8_PROBE_OK" in result.stdout
