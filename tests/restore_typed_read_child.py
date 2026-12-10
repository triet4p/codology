"""Typed-read observations from one installed candidate child process.

This support module runs only inside a child of the non-editable candidate,
staged beside the byte-pinned application it drives. It opens the FIELD
business database under the given root, builds the host key registry and
the public typed read gate for ``finance.budget`` over that file, and walks
authorized pages in ceiling order. No cursor, ref or session token is
carried between invocations: every run is one fresh process.

A refusal is reported as data (``refused`` with the error class name and no
pages), never as a partial page, so the parent can distinguish a proven
refusal from an empty or truncated set.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sys
from pathlib import Path

_APP = Path(__file__).resolve().parent
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

import codology  # noqa: E402
from codology import OrderBy, Principal, ReadGrant, ReadRequest  # noqa: E402
from codology.adapters.sqlite.typed_provider import (  # noqa: E402
    ObjectMaterializer,
    ObjectReadGate,
    inspect_unique_key,
)
from codology.host.authority.keys import HostKeyRegistry  # noqa: E402
from codology.read.schema import FieldGrant  # noqa: E402
from conformance.field_fixture import field_provider  # noqa: E402
from examples.atomic_approval.wiring import (  # noqa: E402
    BUDGET_KEY,
    READ_BUDGET,
    SCOPE,
    typed_budget_schema,
    typed_value_codecs,
)

READER = "typed-reader"
FIELDS = ("ceiling", "reserved")


def _origin() -> dict[str, object]:
    origin = Path(codology.__file__).resolve()
    environment = Path(sys.prefix).resolve()
    site_dirs = [Path(item).resolve() for item in sys.path if "site-packages" in item]
    inventory = sorted(
        (item.metadata["Name"].lower().replace("_", "-"), item.version)
        for item in importlib.metadata.distributions()
    )
    return {
        "origin_in_site_packages": any(
            origin.is_relative_to(site) and site.is_relative_to(environment) for site in site_dirs
        ),
        "inventory": [[name, version] for name, version in inventory],
    }


def _gate(root: Path) -> ObjectReadGate:
    database = root / "business.sqlite3"
    provider = field_provider(database)
    registry = HostKeyRegistry(provider, (BUDGET_KEY,))
    codec = typed_value_codecs()[1]
    proof = inspect_unique_key(
        database,
        BUDGET_KEY,
        table="budget_doc",
        tenant_column="tenant_id",
        key_column="budget_key",
    )
    materializer = ObjectMaterializer(
        (codec,),
        registry,
        authority=FieldGrant(BUDGET_KEY, frozenset(FIELDS)),
        proofs=(proof,),
    )
    return ObjectReadGate(materializer)


def run(root: Path, tenant: str, limit: int) -> dict[str, object]:
    report: dict[str, object] = {
        "domain": "procurement_finance",
        "layout": "field",
        "phase": "typed_read",
        "tenant": tenant,
        **_origin(),
    }
    provider = field_provider(root / "business.sqlite3")
    principal = Principal(READER, tenant, frozenset({READ_BUDGET}))
    grant = ReadGrant(READER, BUDGET_KEY, tenant, (SCOPE,), READ_BUDGET)
    gate = _gate(root)
    pages: list[dict[str, object]] = []
    flat_keys: list[str] = []
    try:
        cursor: str | None = None
        for _ in range(20):
            page = gate.objects(
                provider=provider,
                principal=principal,
                grant=grant,
                schema=typed_budget_schema(),
                request=ReadRequest(FIELDS),
                order=OrderBy("ceiling"),
                cursor=cursor,
                limit=limit,
                count_requested=True,
            )
            keys = [item.key for item in page.objects]
            pages.append(
                {
                    "keys": keys,
                    "revisions": [item.revision for item in page.objects],
                    "ceilings": [item.values["ceiling"] for item in page.objects],
                    "count": page.count,
                    "has_cursor": page.next_cursor is not None,
                }
            )
            flat_keys.extend(keys)
            cursor = page.next_cursor
            if cursor is None:
                break
        else:
            raise AssertionError("pagination did not terminate")
    except Exception as error:
        report["refused"] = True
        report["error"] = type(error).__name__
        report["pages"] = []
        report["keys"] = []
        return report
    report["refused"] = False
    report["error"] = None
    report["pages"] = pages
    report["keys"] = flat_keys
    report["counts"] = [page["count"] for page in pages]
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--limit", type=int, default=2)
    args = parser.parse_args()
    report = run(args.root, args.tenant, args.limit)
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
