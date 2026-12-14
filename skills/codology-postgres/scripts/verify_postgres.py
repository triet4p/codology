"""Static checks for the Codology PostgreSQL skill, plus an honest live leg.

Run from the repository root::

    uv run --locked --no-dev python skills/codology-postgres/scripts/verify_postgres.py

Static legs (no server, no credential, no network):

1. the ``postgres`` extra is declared and pinned in ``pyproject.toml``
2. importing ``codology`` needs no driver (``psycopg`` is not pulled in)
3. the sample host config carries placeholders only, no real DSN
4. profile selection is fail-closed: both/neither selector -> exit 2,
   unknown profile -> exit 2, missing ``REPL_LAB_PG_URL`` -> exit 1

Live leg: attempted **only** when ``REPL_LAB_PG_URL`` is already set in the
environment — meaning an isolated lab server was provisioned for this
workspace. It then runs the read-only ``postgres-lab`` profile check (no
write capability is selected on that route). When the variable is unset the
live leg prints ``BLOCKED`` and the script still exits 0 on the static legs;
the final line distinguishes STATIC PASS from live proof, so a static pass
is never mistaken for a live one.

Run with the extra for the live leg to have its driver available::

    uv run --locked --extra postgres python skills/codology-postgres/scripts/verify_postgres.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

LAB_ENV = "REPL_LAB_PG_URL"


def fail(message: str) -> None:
    raise SystemExit(f"FAIL: {message}")


def run_cli(args: list[str], *, with_lab_env: bool) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if not with_lab_env:
        env.pop(LAB_ENV, None)
    return subprocess.run(
        [sys.executable, "-m", "examples.replenishment", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def expect(proc: subprocess.CompletedProcess[str], code: int, needle: str, step: str) -> None:
    output = proc.stdout + proc.stderr
    if proc.returncode != code:
        fail(f"{step}: expected exit {code}, got {proc.returncode}:\n{output}")
    if needle not in output:
        fail(f"{step}: expected {needle!r} in output:\n{output}")
    print(f"observed[{step}]: exit {code}, saw {needle!r}")


def static_extra() -> None:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extra = data["project"]["optional-dependencies"].get("postgres")
    if extra != ["psycopg[binary]==3.3.9"]:
        fail(f"static-extra: expected pinned postgres extra, got {extra!r}")
    print("observed[static-extra]: postgres extra pins psycopg[binary]==3.3.9")


def static_base_import() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, codology; "
            "print(codology.__version__); "
            "print('psycopg-imported' if 'psycopg' in sys.modules else 'no-driver')",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or "no-driver" not in proc.stdout:
        fail(
            "static-base-import: expected clean codology import without driver:\n"
            f"{proc.stdout}{proc.stderr}"
        )
    version = proc.stdout.strip().splitlines()[0]
    print(f"observed[static-base-import]: codology {version} imported, no driver pulled in")


def static_sample_config() -> None:
    path = REPO_ROOT / "skills" / "codology-postgres" / "references" / "host-config.example.py"
    text = path.read_text(encoding="utf-8")
    for token in ("<schema-name>", "<writer-role>", "<reader-role>", "<mapping-version>"):
        if token not in text:
            fail(f"static-sample-config: missing placeholder {token!r}")
    for dsn in re.findall(r"postgresql://\S+", text):
        if "<" not in dsn or ">" not in dsn:
            fail(f"static-sample-config: DSN without placeholders looks real: {dsn!r}")
    print("observed[static-sample-config]: placeholders only, no real DSN")


def static_selection() -> None:
    expect(
        run_cli(["read", "--profile", "postgres-lab"], with_lab_env=False),
        1,
        LAB_ENV,
        "missing-env",
    )
    expect(
        run_cli(
            ["read", "--db", ".tmp/unused.sqlite", "--profile", "postgres-lab"],
            with_lab_env=False,
        ),
        2,
        "exactly one of --db or --profile",
        "both-selectors",
    )
    expect(
        run_cli(["read"], with_lab_env=False),
        2,
        "exactly one of --db or --profile",
        "no-selector",
    )
    expect(
        run_cli(["read", "--profile", "nope-lab"], with_lab_env=False),
        2,
        "invalid choice",
        "unknown-profile",
    )
    print("observed[static-selection]: selection is fail-closed, no fallback backend")


def live_leg() -> bool:
    if not os.environ.get(LAB_ENV):
        print(
            "observed[live] BLOCKED: "
            f"{LAB_ENV} is not set in this environment, so no isolated lab server "
            "was available to check; static legs above are not live proof"
        )
        return False
    proc = run_cli(["read", "--profile", "postgres-lab"], with_lab_env=True)
    expect(proc, 0, "product-1", "live-read")
    if "product-2" not in proc.stdout:
        fail(f"live-read: expected product-2 in output:\n{proc.stdout}{proc.stderr}")
    print("observed[live-read]: postgres-lab read returned the lab products (read-only session)")
    return True


def main() -> int:
    static_extra()
    static_base_import()
    static_sample_config()
    static_selection()
    live = live_leg()
    if live:
        print("PASS (static + live): fail-closed selection held; live read observed")
    else:
        print("PASS (static only; live check BLOCKED): no live proof claimed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
