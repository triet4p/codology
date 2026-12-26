"""Subprocess contract tests for the author-facing model CLI."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

from codology.author import compiler_api
from codology.model.snapshot import DefinitionKey
from examples.replenishment import model as replenishment

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "examples" / "replenishment" / "model.py"
PRODUCT = DefinitionKey("replenishment.product", "1.0.0")
_PINNED_SHA256 = "171c67af7b3b1aa885d37201836c7b55b4e02c9a5c163fe629a7ba281980525d"


def _cli(*arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [sys.executable, "-m", "codology.author.cli", *arguments],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )


def test_check_accepts_replenishment_model_in_subprocess() -> None:
    result = _cli("check", "--model", str(MODEL))

    assert result.returncode == 0
    assert result.stdout.strip() == b"ok"


def test_export_matches_api_and_writes_canonical_replenishment_bytes(tmp_path: Path) -> None:
    expected = compiler_api.export(
        (replenishment.REPLENISHMENT_GROUP, replenishment.PURCHASE_ORDER_GROUP),
        (PRODUCT,),
    )
    result = _cli("export", "--model", str(MODEL), "--root", "replenishment.product@1.0.0")

    assert result.returncode == 0
    assert hashlib.sha256(result.stdout).hexdigest() == _PINNED_SHA256
    assert result.stdout == expected

    output = tmp_path / "product.ir.json"
    written = _cli(
        "export",
        "--model",
        str(MODEL),
        "--root",
        "replenishment.product@1.0.0",
        "--out",
        str(output),
    )

    assert written.returncode == 0
    assert output.read_bytes() == expected


def test_broken_model_check_and_export_fail_without_touching_output(tmp_path: Path) -> None:
    model = tmp_path / "broken.py"
    model.write_text(
        "from codology.declarations import Link, Module, ObjectType\n"
        "class BrokenProduct(ObjectType):\n"
        "    identity = 'broken.product'\n"
        "    version = '1.0.0'\n"
        "    warehouse = Link['missing.warehouse', 'one', 'navigable', 'required']\n"
        "class BrokenCatalog(Module):\n"
        "    identity = 'broken.catalog'\n"
        "    version = '1.0.0'\n"
        "    exports = (BrokenProduct,)\n",
        encoding="utf-8",
    )

    checked = _cli("check", "--model", str(model))
    assert checked.returncode == 1
    assert b"unresolved-reference" in checked.stdout

    absent_output = tmp_path / "absent.ir.json"
    failed_export = _cli(
        "export",
        "--model",
        str(model),
        "--root",
        "broken.product@1.0.0",
        "--out",
        str(absent_output),
    )
    assert failed_export.returncode == 1
    assert b"unresolved-reference" in failed_export.stderr
    assert not absent_output.exists()

    existing_output = tmp_path / "existing.ir.json"
    original = b"keep these bytes unchanged"
    existing_output.write_bytes(original)
    failed_export = _cli(
        "export",
        "--model",
        str(model),
        "--root",
        "broken.product@1.0.0",
        "--out",
        str(existing_output),
    )
    assert failed_export.returncode == 1
    assert b"unresolved-reference" in failed_export.stderr
    assert existing_output.read_bytes() == original


def test_missing_or_unrecognized_model_returns_usage_failure_without_traceback(
    tmp_path: Path,
) -> None:
    missing = _cli("check", "--model", str(tmp_path / "missing.py"))
    assert missing.returncode == 2
    assert b"Traceback" not in missing.stderr

    model_without_module = tmp_path / "no_module.py"
    model_without_module.write_text("VALUE = 1\n", encoding="utf-8")
    unrecognized = _cli("check", "--model", str(model_without_module))
    assert unrecognized.returncode == 2
    assert b"Module declaration" in unrecognized.stderr
    assert b"Traceback" not in unrecognized.stderr


def test_export_rejects_malformed_root_as_usage_failure() -> None:
    result = _cli("export", "--model", str(MODEL), "--root", "not-a-root")

    assert result.returncode == 2
    assert b"Traceback" not in result.stderr
