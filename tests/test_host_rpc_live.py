"""Opt-in live proof: a real OMP process emits a host-tool callback.

Run with `CODOLOGY_HOST_RPC_LIVE=1 uv run pytest -q -s tests/test_host_rpc_live.py`.
The test is skipped by default because it needs the operator-approved OMP build,
an authenticated provider profile and a model turn. No secret value is read,
printed or written; only the non-secret callback correlation is reported.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

from codology.host.authority.login import HostLogin, PasswordProfile
from codology.host.authority.session import SessionRegistry
from codology.host.authority.store import AuthorityStore
from codology.host.launcher import LaunchProfile, launch_child
from codology.host.rpc import (
    HostRpcChannel,
    HostToolCall,
    HostToolDefinition,
    SessionGrantSet,
    ToolReply,
)

PASSWORD = "correct horse battery staple"
LOGIN_NAME = "rpc-live@example.test"
TOOL_NAME = "host_echo"
CHILD = "live-child"
CHANNEL = "live-pipe"
FAST = PasswordProfile(time_cost=2, memory_cost=19_456, parallelism=1)
PROMPT = (
    "Call the host_echo tool exactly once with message=live-omp-echo. "
    "Do not call any other tool. Stop when it returns."
)

pytestmark = pytest.mark.skipif(
    os.environ.get("CODOLOGY_HOST_RPC_LIVE") != "1",
    reason="live OMP process, provider credentials and model turn are opt-in",
)


def test_real_omp_emits_host_tool_call_to_session_bound_channel() -> None:
    root = Path(__file__).resolve().parents[1] / ".tmp" / "host-rpc-live" / uuid4().hex
    root.mkdir(parents=True, exist_ok=True)
    workspace = root / "workspace"
    workspace.mkdir()
    try:
        authority = AuthorityStore(root / "authority.sqlite3")
        authority.initialize()
        authority.create_account(
            "live-subject",
            LOGIN_NAME,
            actor="operator",
            credential_hash=FAST.hash_password(PASSWORD),
        )
        authority.create_tenant("live-tenant", "Live Tenant", actor="operator")
        authority.add_membership("live-subject", "live-tenant", actor="operator")
        login = HostLogin(authority, root / "guard.sqlite3", profile=FAST)
        identity = login.login(LOGIN_NAME, PASSWORD)
        registry = SessionRegistry(authority)
        ticket = registry.open(identity, tenant="live-tenant", child=CHILD, channel=CHANNEL)

        child = launch_child(
            LaunchProfile(
                workspace=workspace,
                child_id=CHILD,
                channel_id=CHANNEL,
                provider_credentials="omp_profile",
            )
        )
        channel: HostRpcChannel | None = None
        try:
            channel = HostRpcChannel(
                child,
                registry,
                ticket,
                [
                    HostToolDefinition(
                        name=TOOL_NAME,
                        description="Return a fixed harmless token from the host",
                        parameters={
                            "type": "object",
                            "properties": {"message": {"type": "string"}},
                            "required": ["message"],
                            "additionalProperties": False,
                        },
                    )
                ],
                call_timeout=150.0,
                dispatch_timeout=30.0,
            )
            observation = channel.open()
            assert observation.registered_tools == (TOOL_NAME,)
            assert (observation.subject, observation.tenant) == ("live-subject", "live-tenant")
            channel.prompt(PROMPT)

            def reply(call: HostToolCall, grants: SessionGrantSet) -> ToolReply:
                assert call.tool_name == TOOL_NAME
                assert grants.subject == observation.subject
                assert grants.tenant == observation.tenant
                return ToolReply(("live-ok",))

            served = channel.serve_one(reply)
            assert served.outcome == "answered"
            print(
                "LIVE_CALLBACK "
                + json.dumps(
                    {
                        "id": served.call.id,
                        "toolCallId": served.call.tool_call_id,
                        "toolName": served.call.tool_name,
                        "arguments": dict(served.call.arguments),
                        "subject": observation.subject,
                        "tenant": observation.tenant,
                    },
                    sort_keys=True,
                )
            )
        finally:
            channel.close() if channel is not None else child.close()
    finally:
        shutil.rmtree(root, ignore_errors=True)
