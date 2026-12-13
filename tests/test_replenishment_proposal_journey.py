"""The explained-proposal journey ties the decision into the reading entry.

Expected operands and quantities are hand-computed from raw fixture rows
read back over a plain SQLite observer connection (available =
``on_hand - reserved_stock``, shortage clamped at zero); the code under
test is the command/Python-consumer selection, the reserved binding,
the governed proposal computation it delegates to, and the JSON
rendering. The command and the Python consumer must agree exactly on
the same fixture, a chosen set must be the same set on both paths, and
every refusal — wrong fixture kind, invalid member, denied authority,
lab profile without a reservation source — writes nothing and leaks
nothing. The pre-existing ``read``/``decide`` commands keep their
published results on the base fixture.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from codology.read.schema import FieldGrant, FieldValueRejected, ProjectionRefused
from examples.replenishment import explained_proposals
from examples.replenishment.__main__ import main as cli_main
from examples.replenishment.available_stock import bind_reserved
from examples.replenishment.binding import BindingRefused
from examples.replenishment.explained_proposals import (
    product_selection,
    proposals_for_database,
    proposals_for_wiring,
)
from examples.replenishment.fixture import create_fixture_database
from examples.replenishment.model import AVAILABLE_STOCK_SHORTAGE, PRODUCT
from examples.replenishment.reserved_fixture import create_reserved_fixture_database

REPO_ROOT = Path(__file__).resolve().parents[1]
_CANARY_PRODUCT = "product-canary-9911"


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "examples.replenishment", *arguments],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _reserved(tmp_path: Path) -> Path:
    return create_reserved_fixture_database(tmp_path / "inventory-reserved.sqlite")


def _dump(database: Path) -> str:
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as conn:
        return "\n".join(conn.iterdump())


def _oracle(database: Path) -> tuple[tuple[str, int, int, int, int, int], ...]:
    """(id, on_hand, reserved, target, available, shortage) per lab row, by raw SQL."""
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as conn:
        rows: list[tuple[str, int, int, int]] = conn.execute(
            "SELECT id, on_hand, reserved_stock, target_stock FROM products "
            "WHERE tenant = 'lab' ORDER BY id"
        ).fetchall()
    expected: list[tuple[str, int, int, int, int, int]] = []
    for key, on_hand, reserved, target in rows:
        available = on_hand - reserved
        expected.append((key, on_hand, reserved, target, available, max(0, target - available)))
    return tuple(expected)


def test_command_and_python_consumer_agree_with_raw_oracle(tmp_path: Path) -> None:
    database = _reserved(tmp_path)
    before = _dump(database)

    proposals = proposals_for_database(database)
    oracle = _oracle(database)

    assert tuple(proposal.product.key for proposal in proposals) == tuple(row[0] for row in oracle)
    assert tuple(
        (
            proposal.operands.on_hand,
            proposal.operands.reserved_stock,
            proposal.operands.target_stock,
            proposal.operands.available_stock,
            proposal.quantity,
        )
        for proposal in proposals
    ) == tuple(row[1:] for row in oracle)
    assert tuple(proposal.warehouse.key for proposal in proposals) == ("warehouse-1",) * len(oracle)
    assert tuple(proposal.supplier.key for proposal in proposals) == ("supplier-1",) * len(oracle)
    assert all(proposal.rule == AVAILABLE_STOCK_SHORTAGE for proposal in proposals)
    assert len({proposal.input_fingerprint for proposal in proposals}) == len(oracle)
    assert all(len(proposal.input_fingerprint) == 64 for proposal in proposals)

    completed = _run_cli("propose", "--db", str(database))

    assert completed.returncode == 0, completed.stderr
    rendered = json.loads(completed.stdout)["proposals"]
    assert [
        (entry["product"]["key"], entry["quantity"], entry["input_fingerprint"])
        for entry in rendered
    ] == [
        (proposal.product.key, proposal.quantity, proposal.input_fingerprint)
        for proposal in proposals
    ]
    assert [entry["operands"] for entry in rendered] == [
        {
            "on_hand": proposal.operands.on_hand,
            "reserved_stock": proposal.operands.reserved_stock,
            "target_stock": proposal.operands.target_stock,
            "available_stock": proposal.operands.available_stock,
        }
        for proposal in proposals
    ]
    assert [entry["rule"] for entry in rendered] == [
        {
            "identity": AVAILABLE_STOCK_SHORTAGE.identity,
            "version": AVAILABLE_STOCK_SHORTAGE.version,
        }
    ] * len(oracle)
    assert [entry["reason_code"] for entry in rendered] == [
        "available_stock_below_target" if proposal.quantity > 0 else "available_stock_meets_target"
        for proposal in proposals
    ]
    assert all(entry["product"]["instance_version"] == 1 for entry in rendered)
    # Existential negative: neither path wrote to the fixture file.
    assert _dump(database) == before


def test_product_selection_chooses_the_same_set_on_both_paths(tmp_path: Path) -> None:
    database = _reserved(tmp_path)

    chosen = proposals_for_database(
        database, predicate=product_selection([" product-3 ", "product-1", "product-3"])
    )
    assert tuple(proposal.product.key for proposal in chosen) == ("product-1", "product-3")
    assert tuple(proposal.quantity for proposal in chosen) == (5, 0)
    assert product_selection([]) is None
    assert product_selection([" ", ""]) is None

    completed = _run_cli(
        "propose",
        "--db",
        str(database),
        "--product",
        "product-3",
        "--product",
        "product-1",
        "--product",
        "product-1",
    )

    assert completed.returncode == 0, completed.stderr
    rendered = json.loads(completed.stdout)["proposals"]
    assert [entry["product"]["key"] for entry in rendered] == ["product-1", "product-3"]
    assert [entry["input_fingerprint"] for entry in rendered] == [
        proposal.input_fingerprint for proposal in chosen
    ]

    unknown = _run_cli("propose", "--db", str(database), "--product", "product-unknown")
    assert unknown.returncode == 0, unknown.stderr
    assert json.loads(unknown.stdout) == {"proposals": []}


def test_propose_refuses_database_without_reservation_source_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The base fixture now carries an explicit reservation source, so the
    # refusal is exercised on the same file stripped of that column: a
    # database with no reservation source refuses instead of synthesizing
    # one, and propose still writes nothing.
    database = create_fixture_database(tmp_path / "inventory.sqlite")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("ALTER TABLE products DROP COLUMN reserved_stock")
        connection.commit()
    before = _dump(database)

    assert cli_main(["propose", "--db", str(database)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "binding refused" in captured.err
    assert "reserved_fixture" in captured.err

    with pytest.raises(BindingRefused):
        proposals_for_database(database)
    assert _dump(database) == before


def test_propose_refuses_an_invalid_member_wholly_without_leaking_or_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = _reserved(tmp_path)
    with closing(sqlite3.connect(database)) as conn:
        conn.execute(
            "INSERT INTO products "
            "(id, tenant, scope, name, warehouse_id, supplier_id,"
            " on_hand, reserved_stock, target_stock, version) VALUES "
            f"('{_CANARY_PRODUCT}', 'lab', 'lab', 'Bad', 'warehouse-1', 'supplier-1',"
            " 'many', 0, 10, 1)"
        )
        conn.commit()
    before = _dump(database)

    assert cli_main(["propose", "--db", str(database)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert _CANARY_PRODUCT not in captured.err

    with pytest.raises(FieldValueRejected) as caught:
        proposals_for_database(database)
    assert _CANARY_PRODUCT not in str(caught.value)
    assert _dump(database) == before


def test_propose_selector_refuses_closed_without_a_fallback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A named lab profile carries no reservation source: the selection
    # refuses before any proposal is computed, deterministically.
    assert cli_main(["propose", "--profile", "postgres-lab"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "carries no reserved-stock source" in captured.err
    assert "no fallback" in captured.err

    with pytest.raises(SystemExit) as both:
        cli_main(["propose", "--db", str(tmp_path / "x.sqlite"), "--profile", "postgres-lab"])
    assert both.value.code == 2

    with pytest.raises(SystemExit) as neither:
        cli_main(["propose"])
    assert neither.value.code == 2

    database = _reserved(tmp_path)
    with pytest.raises(SystemExit) as bad_limit:
        cli_main(["propose", "--db", str(database), "--limit", "0"])
    assert bad_limit.value.code == 2

    # A missing database file is the file step (exit 2), never created.
    missing = tmp_path / "missing.sqlite"
    assert cli_main(["propose", "--db", str(missing)]) == 2
    assert not missing.exists()


def test_python_consumer_denied_authority_refuses_without_writing(tmp_path: Path) -> None:
    database = _reserved(tmp_path)
    before = _dump(database)
    denied = FieldGrant(PRODUCT, frozenset({"on_hand", "target_stock"}))

    with pytest.raises(ProjectionRefused):
        proposals_for_wiring(bind_reserved(database), denied)
    assert _dump(database) == before


def test_standalone_module_entry_runs_the_same_journey(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = _reserved(tmp_path)

    assert explained_proposals.main(["--db", str(database), "--product", "product-2"]) == 0
    rendered = json.loads(capsys.readouterr().out)["proposals"]
    assert [(entry["product"]["key"], entry["quantity"]) for entry in rendered] == [
        ("product-2", 10)
    ]


def test_read_and_decide_keep_their_published_results(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = create_fixture_database(tmp_path / "inventory.sqlite")

    assert cli_main(["read", "--db", str(database)]) == 0
    products = json.loads(capsys.readouterr().out)["products"]
    with closing(sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)) as conn:
        raw = conn.execute(
            "SELECT id, on_hand, target_stock FROM products WHERE tenant = 'lab' ORDER BY id"
        ).fetchall()
    assert [(entry["id"], entry["on_hand"], entry["target_stock"]) for entry in products] == raw

    assert cli_main(["decide", "--db", str(database)]) == 0
    proposals = json.loads(capsys.readouterr().out)["proposals"]
    assert [entry["quantity"] for entry in proposals] == [7, 0]
