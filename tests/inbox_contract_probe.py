"""Isolated child probe for one staged queue-contract bundle.

Runs under an installed environment's interpreter with ``-I`` and a working
directory outside the checkout. It imports the installed package first so a
checkout leak is visible, then imports the staged application from the stage
root the parent names, loads and links the requested domain graph, and admits
the requested exact composition against the staged contract descriptor. No
provider exists in this probe and no Function handler is ever dispatched:
admission either passes and reports the graph, or refuses before any call.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import json
import pathlib
import sys
from collections.abc import Mapping
from typing import cast

_BEFORE = set(sys.modules)
import codology  # noqa: E402

_LEAKED = sorted(
    name
    for name in set(sys.modules) - _BEFORE
    if name.startswith(("examples", "tests", "conformance"))
)


def _refusal(reason: str, **extra: object) -> int:
    payload: dict[str, object] = {
        "admitted": False,
        "reason": reason,
        "handler_calls": 0,
        "dispatched": False,
    }
    payload.update(extra)
    print(json.dumps(payload, sort_keys=True))
    return 2


def _origin_ok() -> bool:
    prefix = pathlib.Path(sys.prefix).resolve()
    origin = pathlib.Path(codology.__file__).resolve()
    site_dirs = [pathlib.Path(item).resolve() for item in sys.path if "site-packages" in item]
    return any(origin.is_relative_to(site) and site.is_relative_to(prefix) for site in site_dirs)


def _inventory() -> tuple[tuple[str, str], ...]:
    found = {
        (distribution.metadata["Name"].lower(), distribution.version)
        for distribution in importlib.metadata.distributions()
        if distribution.metadata["Name"]
    }
    return tuple(sorted(found))


def _normalized(record: Mapping[str, object]) -> dict[str, object]:
    fields = record.get("fields", ())
    members = record.get("members", ())
    return {
        "kind": record.get("kind"),
        "owner": record.get("owner"),
        "exported": record.get("exported"),
        "permission": record.get("permission"),
        "fields": tuple(sorted(cast(tuple[tuple[str, str, bool, bool, str | None], ...], fields))),
        "members": tuple(sorted(cast(tuple[str, ...], members))),
        "dependency": record.get("dependency"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=pathlib.Path, required=True)
    parser.add_argument("--bundle", choices=("baseline", "extended"), required=True)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--composition", required=True, help="exact identity@version pin")
    args = parser.parse_args()

    app = args.app.resolve()
    observed: dict[str, object] = {
        "bundle": args.bundle,
        "domain": args.domain,
        "composition": args.composition,
        "installed_from_site_packages": _origin_ok(),
        "checkout_imports": _LEAKED,
        "inventory": [list(item) for item in _inventory()],
        "handler_calls": 0,
        "dispatched": False,
    }
    if _LEAKED or not observed["installed_from_site_packages"]:
        return _refusal("origin_mismatch", **observed)

    sys.path.insert(0, str(app))
    module_name = (
        "examples.inbox_contract.baseline"
        if args.bundle == "baseline"
        else "examples.inbox_contract.extended"
    )
    try:
        bundle_module = importlib.import_module(module_name)
        contract_module = importlib.import_module("examples.inbox_contract.contract")
        request_module = importlib.import_module("examples.inbox_contract.request")
    except ModuleNotFoundError:
        return _refusal("bundle_module_missing", **observed)
    staged = all(
        pathlib.Path(cast(str, module.__file__)).resolve().is_relative_to(app)
        for module in (bundle_module, contract_module, request_module)
    )
    observed["app_modules_from_stage"] = staged
    if not staged:
        return _refusal("app_origin_mismatch", **observed)

    from codology import link, load, snapshot

    definitions: dict[str, dict[str, object]] = {}
    links: list[str] = []
    try:
        contracts = cast(
            Mapping[str, tuple[object, ...]],
            bundle_module.contracts(args.domain),  # type: ignore[attr-defined]
        )
        for groups in contracts.values():
            linked = link(load(*cast(tuple[object, ...], groups)))  # type: ignore[arg-type]
            published = snapshot(linked)
            for key, entry in published.entries.items():
                declaration = linked.definitions[key.identity].definition.declaration
                specs = getattr(declaration, "fieldSpecs", {}) or {}
                fields = tuple(
                    sorted(
                        (
                            name,
                            spec.logical_type.__name__,
                            spec.required,
                            spec.nullable,
                            spec.unit,
                        )
                        for name, spec in sorted(specs.items())
                    )
                )
                members = (
                    tuple(
                        sorted(
                            f"{member.identity}@{member.version}"
                            for member in entry.composition.members
                        )
                    )
                    if entry.composition is not None
                    else ()
                )
                dependency: str | None = None
                for edge in entry.dependencies:
                    if edge.field == "dependency":
                        dependency = f"{edge.target_identity}@{edge.target_version}"
                    elif edge.field not in ("implements", "contract", "member", "dependency"):
                        links.append(f"{key.identity}@{key.version}.{edge.field}")
                record: dict[str, object] = {
                    "kind": entry.kind,
                    "owner": entry.owner,
                    "exported": entry.exported,
                    "permission": entry.permission,
                    "fields": fields,
                    "members": members,
                    "dependency": dependency,
                }
                name = f"{key.identity}@{key.version}"
                if name in definitions and definitions[name] != record:
                    return _refusal("graph_membership_mismatch", differs=[name], **observed)
                definitions[name] = record
    except Exception as exc:  # graph defects refuse before any dispatch
        return _refusal("link_refused", error_type=type(exc).__name__, **observed)

    domain_expected = cast(Mapping[str, object], contract_module.EXPECTED[args.bundle][args.domain])
    expected: Mapping[str, object] = domain_expected
    expected_definitions = {
        name: _normalized(cast(Mapping[str, object], record))
        for name, record in cast(Mapping[str, object], expected["definitions"]).items()
    }
    differs = sorted(
        name
        for name in set(definitions) | set(expected_definitions)
        if definitions.get(name) != expected_definitions.get(name)
    )
    if differs:
        return _refusal("graph_membership_mismatch", differs=differs, **observed)

    compositions = cast(Mapping[str, object], expected["compositions"])
    if args.composition not in compositions:
        return _refusal("composition_pin_unknown", **observed)
    members = definitions[args.composition]["members"]
    observed["admitted"] = True
    observed["reason"] = "admitted"
    observed["members"] = list(cast(tuple[str, ...], members))
    observed["links"] = sorted(links)
    observed["definitions"] = definitions
    observed["query_shape"] = {
        "projection": list(request_module.PROJECTION),
        "predicate_field": request_module.PREDICATE_FIELD,
        "predicate_value": request_module.PREDICATE_VALUE,
        "order_field": request_module.ORDER_FIELD,
        "order_direction": request_module.ORDER_DIRECTION,
        "limit": request_module.LIMIT,
    }
    observed["retained"] = [list(item) for item in contract_module.RETAINED_DEFINITIONS]
    print(json.dumps(observed, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
