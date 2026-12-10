"""Shared session fixtures for the installed durable-workflows matrix.

The provisioned candidate and its single installation are built once per
pytest session and shared by the Library and Procurement installed
modules. Importing the fixture objects into this conftest registers them
session-wide; no other test module requests them.
"""

# pyright: reportPrivateUsage=false

from durable_workflows_candidate_support import _write_report, installed, provisioned  # noqa: F401
from installed_audit_candidate_support import audit_installed, audit_provisioned  # noqa: F401
from pending_restart_support import provisioned_pair  # noqa: F401

__all__ = [
    "_write_report",
    "audit_installed",
    "audit_provisioned",
    "installed",
    "provisioned",
    "provisioned_pair",
]
