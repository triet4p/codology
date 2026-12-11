# pyright: reportPrivateUsage=false
"""Tests for the parent entry point that composes login, session and child."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pytest
from host_operator_support import (
    FAST,
    LOGIN_NAME,
    NEW_PASSWORD,
    PASSWORD,
    SUBJECT,
    TENANT,
    WRONG_PASSWORD,
    FailingChannel,
    FailingSink,
    FakeChild,
    FakeClock,
    InterruptConsole,
    RecordingSink,
    ScriptedConsole,
    bootstrap,
    install_fakes,
    request,
    session,
)

import codology.host.console as host_console
import codology.host.operator as host_operator
from codology.host.authority.login import ThrottleProfile
from codology.host.authority.recovery import (
    ARM_CONFIRMATION,
    RESET_CONFIRMATION,
    ArmRecoveryRequest,
    HostRecovery,
    ResetCredentialRequest,
)
from codology.host.authority.session import (
    ABSOLUTE_TIMEOUT_SECONDS,
    IDLE_TIMEOUT_SECONDS,
    SessionRefused,
)
from codology.host.authority.store import AuthorityStore
from codology.host.launcher import PINNED_VERSION, LaunchProfile, LaunchRefused
from codology.host.operator import (
    OPERATOR_TOOL_NAME,
    OperatorDiagnostic,
    OperatorDiagnosticLog,
    OperatorSession,
    OperatorSessionRefused,
)


@pytest.fixture
def root() -> Iterator[Path]:
    path = Path(__file__).resolve().parents[1] / ".tmp" / "host-operator" / uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    (path / "workspace").mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def test_noninteractive_console_refuses_before_reading_or_spawning(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch)
    sink = RecordingSink()
    console = ScriptedConsole(trusted=False, secrets=(PASSWORD,))
    operator = session(root, console, diagnostics=sink)

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "terminal"
    assert refused.value.stage == "terminal"
    assert refused.value.detail == "not_trusted"
    assert [record.as_record()["detail"] for record in sink.records] == ["not_trusted"]
    assert console.prompts == []
    assert launch.profile is None
    assert operator._registry.active_count == 0


def test_wrong_credential_refuses_without_spawning(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch)
    sink = RecordingSink()
    operator = session(
        root,
        ScriptedConsole(secrets=(WRONG_PASSWORD,)),
        diagnostics=sink,
    )

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "credentials"
    assert refused.value.stage == "login"
    assert refused.value.detail == "credentials"
    assert refused.value.exception == "LoginRefused"
    assert str(refused.value) == "operator session was not accepted"
    record = sink.records[0].as_record()
    assert (record["event"], record["stage"], record["reason"]) == (
        "refused",
        "login",
        "credentials",
    )
    assert record["detail"] == "credentials"
    assert record["exception"] == "LoginRefused"
    payload = sink.text()
    assert WRONG_PASSWORD not in payload
    assert LOGIN_NAME not in payload
    assert TENANT not in payload
    assert PASSWORD not in payload
    assert launch.profile is None
    assert operator._registry.active_count == 0


def test_throttled_login_records_retry_without_account_detail(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    install_fakes(monkeypatch)
    throttle = ThrottleProfile(
        account_failures=2,
        account_window_seconds=300.0,
        account_lockout_seconds=300.0,
    )
    sink = RecordingSink()
    for _ in range(2):
        operator = session(
            root,
            ScriptedConsole(secrets=(WRONG_PASSWORD,)),
            diagnostics=sink,
            throttle=throttle,
        )
        with pytest.raises(OperatorSessionRefused):
            operator.open(request(root))

    operator = session(
        root,
        ScriptedConsole(secrets=(PASSWORD,)),
        diagnostics=sink,
        throttle=throttle,
    )
    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "credentials"
    assert refused.value.stage == "login"
    assert refused.value.detail == "throttled"
    assert refused.value.exception == "LoginRefused"
    assert refused.value.retry_after_seconds is not None
    assert refused.value.retry_after_seconds > 0
    record = sink.records[-1]
    assert record.retry_after_seconds is not None and record.retry_after_seconds > 0
    payload = sink.text()
    assert LOGIN_NAME not in payload
    assert SUBJECT not in payload
    assert WRONG_PASSWORD not in payload


def test_empty_secret_refuses_without_reading_the_store(root: Path) -> None:
    bootstrap(root)
    sink = RecordingSink()
    operator = session(root, ScriptedConsole(secrets=("",)), diagnostics=sink)

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "credentials"
    assert refused.value.stage == "secret"
    assert refused.value.detail == "empty"
    assert sink.records[0].as_record()["stage"] == "secret"


def test_tenant_outside_membership_refuses_without_spawning(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = bootstrap(root)
    store.create_tenant("tenant-b", "Tenant B", actor="operator-a")
    launch, _ = install_fakes(monkeypatch)
    sink = RecordingSink()
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)), diagnostics=sink)

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root, tenant="tenant-b"))

    assert refused.value.reason == "membership"
    assert refused.value.stage == "membership"
    assert refused.value.detail == "missing"
    assert sink.records[0].as_record()["detail"] == "missing"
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
    sink = RecordingSink()
    operator = session(
        root,
        ScriptedConsole(secrets=(PASSWORD,)),
        clock=clock,
        diagnostics=sink,
    )
    operator.open(request(root))

    clock.seconds += IDLE_TIMEOUT_SECONDS

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.check()

    assert refused.value.reason == "expired"
    assert refused.value.stage == "check"
    assert refused.value.detail == "expired"
    assert refused.value.exception == "SessionRefused"
    record = sink.records[-1].as_record()
    assert (record["event"], record["stage"], record["reason"]) == (
        "refused",
        "check",
        "expired",
    )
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
    sink = RecordingSink()
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)), diagnostics=sink)

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "launch"
    assert refused.value.stage == "launch"
    assert refused.value.detail == "workspace"
    assert refused.value.exception == "LaunchRefused"
    assert sink.records[0].as_record()["detail"] == "workspace"
    assert operator._registry.active_count == 0


def test_nonempty_workspace_refuses_before_any_child_process(root: Path) -> None:
    bootstrap(root)
    (root / "workspace" / "occupied.txt").write_text("occupied", encoding="utf-8")
    sink = RecordingSink()
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)), diagnostics=sink)

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "launch"
    assert refused.value.stage == "launch"
    assert refused.value.detail == "workspace"
    assert sink.records[0].as_record()["exception"] == "LaunchRefused"
    assert operator._registry.active_count == 0


def test_missing_executable_records_launch_stage(root: Path) -> None:
    bootstrap(root)
    sink = RecordingSink()
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)), diagnostics=sink)

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root, executable="omp-not-installed-anywhere"))

    assert refused.value.reason == "launch"
    assert refused.value.stage == "launch"
    assert refused.value.detail == "executable"
    assert refused.value.exception == "LaunchRefused"
    assert sink.records[0].as_record()["stage"] == "launch"
    assert operator._registry.active_count == 0


def test_unexpected_launch_error_records_type_only_and_propagates(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)

    def explode(_profile: LaunchProfile) -> FakeChild:
        raise RuntimeError("backend secret detail that must not be logged")

    monkeypatch.setattr(host_operator, "launch_child", explode)
    sink = RecordingSink()
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)), diagnostics=sink)

    with pytest.raises(RuntimeError):
        operator.open(request(root))

    record = sink.records[0].as_record()
    assert (record["event"], record["stage"], record["reason"], record["exception"]) == (
        "error",
        "launch",
        "unexpected",
        "RuntimeError",
    )
    assert "backend secret detail" not in sink.text()
    assert WRONG_PASSWORD not in sink.text()
    assert operator._registry.active_count == 0


def test_diagnostic_sink_failure_does_not_mask_the_refusal(root: Path) -> None:
    bootstrap(root)
    operator = OperatorSession(
        AuthorityStore(root / "authority.sqlite3"),
        ScriptedConsole(secrets=(WRONG_PASSWORD,)),
        root / "guard.sqlite3",
        clock=FakeClock(),
        password_profile=FAST,
        diagnostics=FailingSink(),
    )

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "credentials"
    assert refused.value.stage == "login"
    assert str(refused.value) == "operator session was not accepted"


def test_handshake_failure_closes_the_child_and_ticket(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap(root)
    launch, _ = install_fakes(monkeypatch, channel=FailingChannel)
    sink = RecordingSink()
    operator = session(root, ScriptedConsole(secrets=(PASSWORD,)), diagnostics=sink)

    with pytest.raises(OperatorSessionRefused) as refused:
        operator.open(request(root))

    assert refused.value.reason == "protocol"
    assert refused.value.stage == "rpc"
    assert refused.value.detail == "config"
    assert refused.value.exception == "RpcRefused"
    assert sink.records[0].as_record()["detail"] == "config"
    assert launch.child is not None and launch.child.closed
    assert operator._registry.active_count == 0


def test_diagnostic_log_appends_json_lines_with_owner_mode(root: Path) -> None:
    path = root / "diagnostics.jsonl"
    path.write_text('{"existing":true}\n', encoding="utf-8")
    record = OperatorDiagnostic(
        event="refused",
        stage="login",
        reason="credentials",
        detail="throttled",
        exception="LoginRefused",
        retry_after_seconds=42.5,
        occurred_at="2026-01-01T00:00:00+00:00",
    )

    with OperatorDiagnosticLog(path) as log:
        log.record(record)
        log.record(record)

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    assert json.loads(lines[0]) == {"existing": True}
    parsed = [json.loads(line) for line in lines[1:]]
    assert parsed[0] == record.as_record()
    assert parsed[1]["retry_after_seconds"] == 42.5
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600


def test_console_session_writes_sanitized_diagnostics_and_summary(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bootstrap(root)
    install_fakes(monkeypatch)
    diagnostics = root / "diagnostics.jsonl"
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
            "--diagnostics",
            str(diagnostics),
        ],
        console=ScriptedConsole(secrets=(WRONG_PASSWORD,)),
        output=output,
    )

    captured = capsys.readouterr()
    assert code == 1
    assert output.getvalue() == ""
    assert "refused: operator session was not accepted" in captured.err
    assert "diagnostic stage=login reason=credentials detail=credentials" in captured.err
    assert WRONG_PASSWORD not in captured.err
    payload = diagnostics.read_text(encoding="utf-8")
    lines = payload.splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert (record["event"], record["stage"], record["reason"]) == (
        "refused",
        "login",
        "credentials",
    )
    assert record["detail"] == "credentials"
    assert record["exception"] == "LoginRefused"
    for forbidden in (WRONG_PASSWORD, PASSWORD, LOGIN_NAME, TENANT):
        assert forbidden not in payload
        assert forbidden not in captured.err


def test_console_session_without_diagnostics_keeps_the_uniform_refusal(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bootstrap(root)
    install_fakes(monkeypatch)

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
        console=ScriptedConsole(secrets=(WRONG_PASSWORD,)),
        output=StringIO(),
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "refused: operator session was not accepted" in captured.err
    assert "diagnostic " not in captured.err
    assert "detail=" not in captured.err
    assert WRONG_PASSWORD not in captured.err


def test_console_session_refuses_diagnostics_on_the_authority_store(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bootstrap(root)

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
            "--diagnostics",
            str(root / "authority.sqlite3"),
        ],
        console=ScriptedConsole(secrets=(PASSWORD,)),
        output=StringIO(),
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "refused: diagnostic log must not be the authority store or login guard" in captured.err
    assert AuthorityStore(root / "authority.sqlite3").account(SUBJECT) is not None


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
