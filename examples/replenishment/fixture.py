"""Create a new replenishment fixture database from the seeded inventory SQL.

The target file must not exist yet: seeding never overwrites, resets, or
migrates an existing database. Callers who need a fresh fixture choose a new
path for each run.
"""

from __future__ import annotations

import argparse
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

_SEED_SQL = Path(__file__).resolve().parent / "fixtures" / "inventory.sql"


def create_fixture_database(path: Path) -> Path:
    """Create a fixture database at ``path`` from the deterministic seed SQL.

    Raises:
        FileExistsError: If ``path`` already exists.
        OSError: If the parent directory cannot be created or the seed
            script cannot be read.
        sqlite3.Error: If applying the seed SQL fails; the partially
            created target file is removed.
    """
    target = Path(path)
    if target.exists():
        raise FileExistsError(
            f"refusing to overwrite existing database: {target} (choose a new file)"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        # Reserve the path exclusively so a concurrent creator cannot win
        # the race between the existence check above and opening SQLite.
        target.touch(exist_ok=False)
    except FileExistsError:
        raise FileExistsError(
            f"refusing to overwrite existing database: {target} (choose a new file)"
        ) from None
    sql = _SEED_SQL.read_text(encoding="utf-8")
    try:
        with closing(sqlite3.connect(target)) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.executescript(sql)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m examples.replenishment.fixture",
        description="Create a new replenishment fixture database.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="path of the new database file to create (must not exist)",
    )
    args = parser.parse_args(argv)
    try:
        target = create_fixture_database(args.db)
    except FileExistsError as exc:
        parser.error(str(exc))
    print(f"created fixture database: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
