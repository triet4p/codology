"""The developer preview entry plans the order journey without committing.

From the same first-shortage proposal, ``preview`` shows the purchase
order the separate ``order`` invoke would create — business values only,
``committed: false``, no order identity — and leaves the fixture
byte-identical with no ledger claim, so the same request key still
commits on the real invoke afterwards. The committed readback is the
published ``order`` output, observably different from the preview. Lab
profiles carry no preview path and refuse closed with no fallback to the
SQLite writer; the published ``order``/``decide`` contracts are unchanged.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from codology.actions.planning import PreviewResult
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.runtime import place_order, preview_order

REPO_ROOT = Path(__file__).resolve().parents[1]
_REQUEST_KEY = "preview-journey-1"


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    env = {key: value for key, value in os.environ.items() if key != "REPL_LAB_PG_URL"}
    return subprocess.run(
        [sys.executable, "-m", "examples.replenishment", *arguments],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _fixture(tmp_path: Path) -> Path:
    return create_fixture_database(tmp_path / "inventory.sqlite")


def _counts(database: Path) -> tuple[int, int]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        orders = connection.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()
        ledger = connection.execute("SELECT COUNT(*) FROM request_ledger").fetchone()
    assert orders is not None and ledger is not None
    return int(orders[0]), int(ledger[0])


def _orders(database: Path) -> list[tuple[str, str, str, str, int, str]]:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            "SELECT id, product_id, warehouse_id, supplier_id, quantity, request_key "
            "FROM purchase_orders ORDER BY id"
        ).fetchall()
    return [(str(r[0]), str(r[1]), str(r[2]), str(r[3]), int(r[4]), str(r[5])) for r in rows]


def _digest(database: Path) -> str:
    return hashlib.sha256(database.read_bytes()).hexdigest()


def test_preview_then_invoke_same_proposal_on_fixture(tmp_path: Path) -> None:
    database = _fixture(tmp_path)
    before = _digest(database)

    previewed = _run_cli("preview", "--db", str(database), "--request-key", _REQUEST_KEY)
    assert previewed.returncode == 0, previewed.stderr
    assert previewed.stderr == ""
    payload = cast(dict[str, object], json.loads(previewed.stdout))
    # The preview is observably not a commit: no order identity, no ledger
    # claim, and the business values are labelled as what would be created.
    assert payload["preview"] is True
    assert payload["committed"] is False
    assert payload["status"] == "would_create"
    assert payload["kind"] == "planned"
    assert payload["action"] == "replenishment.create_purchase_order@1.0.0"
    assert "id" not in payload and "order_id" not in payload
    assert "COMMITTED" not in previewed.stdout
    creates = cast(list[dict[str, object]], payload["creates"])
    assert len(creates) == 1
    assert creates[0]["resource"] == "replenishment.purchase_order"
    values = cast(dict[str, object], creates[0]["values"])
    assert values == {
        "product_id": "product-1",
        "warehouse_id": "warehouse-1",
        "supplier_id": "supplier-1",
        "quantity": 7,
        "request_key": _REQUEST_KEY,
    }
    assert payload["writes"] == []
    assert payload["invoke_separately"] == (
        f"python -m examples.replenishment order --db {database} --request-key {_REQUEST_KEY}"
    )
    assert _counts(database) == (0, 0)
    assert _digest(database) == before

    # The separate invoke with the same proposal and key is the first real
    # claim: it commits (no replay line) and reads the order back.
    committed = _run_cli("order", "--db", str(database), "--request-key", _REQUEST_KEY)
    assert committed.returncode == 0, committed.stderr
    assert not committed.stdout.startswith("replay:")
    order = cast(dict[str, object], json.loads(committed.stdout))
    assert order["quantity"] == 7
    assert order["request_key"] == _REQUEST_KEY
    assert cast(dict[str, object], order["product"])["id"] == "product-1"
    order_id = str(order["id"])
    assert _counts(database) == (1, 1)
    observed = _orders(database)
    assert len(observed) == 1
    assert observed[0][0] == order_id
    # Committed business fields equal the previewed ones; the official id
    # exists only now, in the invoke output and the stored row.
    assert observed[0][1:] == (
        str(values["product_id"]),
        str(values["warehouse_id"]),
        str(values["supplier_id"]),
        int(cast(int, values["quantity"])),
        str(values["request_key"]),
    )
    assert order_id not in previewed.stdout


def test_python_preview_matches_the_journey_and_writes_nothing(tmp_path: Path) -> None:
    database = _fixture(tmp_path)
    before = _digest(database)

    result = preview_order(database, _REQUEST_KEY)

    assert isinstance(result, PreviewResult)
    assert result.kind == "planned"
    assert result.would_create
    assert result.writes == ()
    assert len(result.creates) == 1
    fields = {a.column: a.value for a in result.creates[0].values}
    assert fields["product_id"] == "product-1"
    assert fields["quantity"] == 7
    assert fields["request_key"] == _REQUEST_KEY
    assert _counts(database) == (0, 0)
    assert _digest(database) == before

    report = place_order(database, _REQUEST_KEY)
    assert (report.product_id, report.quantity) == ("product-1", 7)
    assert _counts(database) == (1, 1)


@pytest.mark.parametrize("profile", ["postgres-lab", "databricks-lab"])
def test_preview_on_a_lab_profile_refuses_without_fallback(profile: str) -> None:
    completed = _run_cli("preview", "--profile", profile, "--request-key", _REQUEST_KEY)
    assert completed.returncode == 1
    assert "no preview was computed" in completed.stderr
    assert "no fallback backend is tried" in completed.stderr
    assert completed.stdout == ""


def test_preview_selector_and_key_validation(tmp_path: Path) -> None:
    database = _fixture(tmp_path)

    both = _run_cli(
        "preview",
        "--db",
        str(database),
        "--profile",
        "postgres-lab",
        "--request-key",
        _REQUEST_KEY,
    )
    assert both.returncode == 2
    assert "exactly one of --db or --profile" in both.stderr
    assert both.stdout == ""

    neither = _run_cli("preview", "--request-key", _REQUEST_KEY)
    assert neither.returncode == 2
    assert "exactly one of --db or --profile" in neither.stderr

    blank = _run_cli("preview", "--db", str(database), "--request-key", " ")
    assert blank.returncode == 2
    assert "request key is empty at the preview step" in blank.stderr
    assert blank.stdout == ""

    missing = _run_cli(
        "preview",
        "--db",
        str(tmp_path / "missing.sqlite"),
        "--request-key",
        _REQUEST_KEY,
    )
    assert missing.returncode == 2
    assert "database file does not exist" in missing.stderr
    assert _counts(database) == (0, 0)


def test_preview_refuses_a_wrong_binding_without_writing(tmp_path: Path) -> None:
    database = tmp_path / "not-a-fixture.sqlite"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE unrelated (id TEXT)")
        connection.commit()

    completed = _run_cli("preview", "--db", str(database), "--request-key", _REQUEST_KEY)
    assert completed.returncode == 1
    assert "binding refused" in completed.stderr
    assert "before previewing" in completed.stderr
    assert completed.stdout == ""
