"""Installed-candidate runner for host audit evidence on both domains.

Staged beside a byte-pinned application outside the checkout and executed
with the admitted candidate interpreter, one fresh process per vector.
Every surface driven here is a real runtime module from the staged
application or the installed ``codology`` package; the runner builds
hosts, drives Function/Action/audit gates and prints one JSON report.
The parent judges every row through independent read-only observers.
"""

# pyright: reportPrivateUsage=false, reportUnusedFunction=false, reportUnusedClass=false

from __future__ import annotations

import importlib.metadata
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))


import codology  # noqa: E402
from codology.actions.audit import AuditFactsPage, AuditSinkUnavailable  # noqa: E402
from codology.host.rpc import HostToolCall, ToolReply  # noqa: E402
from examples.atomic_approval import wiring as atomic_wiring  # noqa: E402

AUDITOR = "audit-reader"
AUDITOR_RO = "audit-reader-ro"
AUDITOR_WRONG = "audit-wrong-scope"
BUSINESS_ONLY = "business-only"
AUDIT_CHILD = "audit-child"
AUDIT_CHANNEL = "audit-channel"
PROC_TENANT = atomic_wiring.TENANT_A
PROC_SCOPE = atomic_wiring.SCOPE
CANARY = "canary-sensitive-value"


def _origin() -> dict[str, object]:
    origin = Path(codology.__file__).resolve()
    inventory = sorted(
        (d.metadata["Name"].lower().replace("_", "-"), d.version)
        for d in importlib.metadata.distributions()
    )
    return {
        "pid": os.getpid(),
        "codology_origin": str(origin),
        "origin_in_site_packages": "site-packages" in origin.parts,
        "inventory": [list(item) for item in inventory],
    }


def _body(reply: ToolReply) -> dict[str, object] | None:
    if reply.is_error or not reply.texts:
        return None
    parsed: object = json.loads(reply.texts[0])
    return cast(dict[str, object], parsed) if isinstance(parsed, dict) else None


def _dispatch(
    toolset: object,
    name: str,
    arguments: dict[str, object],
    grants: object,
    call_id: str = "call-audit-1",
) -> ToolReply:
    return toolset.dispatch(  # type: ignore[attr-defined]
        HostToolCall(call_id, "toolu-" + call_id, name, arguments), grants
    )


class _CountingProvider:
    """Delegating provider proxy that counts read-entry calls."""

    def __init__(self, inner: object) -> None:
        self._inner = inner
        self.calls = 0

    def fetch(self, request: object) -> object:
        self.calls += 1
        return self._inner.fetch(request)  # type: ignore[attr-defined]

    def resolve(self, ref: object, grant: object) -> object:
        self.calls += 1
        return self._inner.resolve(ref, grant)  # type: ignore[attr-defined]

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


class _DownReader:
    """An audit reader whose sink is unavailable."""

    def read_facts(
        self,
        *,
        tenant_id: str,
        definition_identity: str,
        definition_version: str,
        scopes: Sequence[str],
        correlation_id: str | None,
        after_rowid: int,
        limit: int,
    ) -> AuditFactsPage:
        raise AuditSinkUnavailable("the audit sink is unavailable.")
