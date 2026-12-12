"""The replenishment example must run without the host extra.

In a fresh interpreter, importing the example's model and decision modules
and deciding over a fixture database must succeed without loading ``argon2``
or any ``codology.host.*`` module, and must keep the established quantities
and reasons (7 shortage, 0 sufficient).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

_SCRIPT = """
import sys
import tempfile
from pathlib import Path

import examples.replenishment.decision  # noqa: F401
import examples.replenishment.model  # noqa: F401
from examples.replenishment.decision import decide_database
from examples.replenishment.fixture import create_fixture_database

with tempfile.TemporaryDirectory() as tmp:
    database = create_fixture_database(Path(tmp) / "replenishment.sqlite")
    proposals = decide_database(database)

leaked = sorted(
    name
    for name in sys.modules
    if name == "argon2" or name.startswith("codology.host")
)
print("leaked:", leaked)
for proposal in proposals:
    print(proposal.quantity, proposal.reason)
"""


def test_example_decides_without_host_extra() -> None:
    completed = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "leaked: []" in completed.stdout
    assert "7 thiếu hàng" in completed.stdout
    assert "0 đã đủ" in completed.stdout
