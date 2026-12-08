"""Independently held exact read-closure pins for the governed inbox lane.

The canonical manifests in ``installed_inbox_read_closures.json`` were recorded
once from the reviewed source revision and are checked in as trusted input. A
test decodes and rehashes that record; it never derives an expected pin from
the linked graph it is checking. Binding then places those pins in the host's
read gates, so direct queries and read-only Functions resolve through the same
host-owned catalog and refuse before a provider fetch or handler session when
a pin is absent, points at another root or disagrees with actual bytes.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, cast

from codology import (
    PinnedReadManifest,
    decode_read_manifest,
    link,
    read_manifest_digest,
)
from codology import (
    load as load_declarations,
)
from codology.host.read.function_call import (
    FunctionPageContract,
    FunctionResult,
    call_function,
)
from codology.host.read.function_set_read import FunctionSetPage, FunctionSetReads
from codology.host.read.set_read_query import PinnedSetReadQuery, SetReadPage
from codology.model.linking import LinkedDeclarations
from codology.model.read_manifest import (
    ReadClosureCatalog,
    resolve_read_closure,
)
from examples.domain_read import declarations
from examples.domain_read.fixture import QueueFixture, build
from examples.domain_read.manifest import load_manifest
from examples.domain_read.request import queue_request

FORMAT: Literal["codology.inbox-read-closures/1"] = "codology.inbox-read-closures/1"
REVISION = "80edfcf8092731183213cd2bff27970aa3787896"
PATH = Path(__file__).with_name("installed_inbox_read_closures.json")
DOMAINS: tuple[str, ...] = ("procurement_finance", "library")
ROLES: tuple[Literal["composition", "function"], ...] = ("composition", "function")
SCENARIOS: tuple[str, ...] = (
    "positive",
    "positive_with_alternate",
    "missing_composition",
    "missing_function",
    "wrong_root_composition",
    "wrong_root_function",
    "wrong_digest_composition",
    "wrong_digest_function",
)


class ReadClosureInputError(ValueError):
    """A held read-closure record is missing, malformed or disagrees with its pin."""

    def __init__(self, reason: str) -> None:
        super().__init__("inbox read closure input refused: " + reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class TrustedPin:
    """One reference and the independently locked exact manifest it names."""

    reference: str
    manifest: PinnedReadManifest
    manifest_digest: str
    payload_digest: str


@dataclass(frozen=True, slots=True)
class TrustedPins:
    """The two exact roots for each domain, held outside the graph under test."""

    entries: Mapping[str, Mapping[Literal["composition", "function"], TrustedPin]]

    def catalog(
        self,
        *,
        omit: Sequence[str] = (),
        overrides: Mapping[str, PinnedReadManifest | None] | None = None,
    ) -> ReadClosureCatalog:
        """Expose the held manifests as a host catalog with named damages applied."""
        entries: dict[str, PinnedReadManifest] = {
            pin.reference: pin.manifest
            for role_pins in self.entries.values()
            for pin in role_pins.values()
        }
        for reference in omit:
            entries.pop(reference, None)
        for reference, manifest in (overrides or {}).items():
            if manifest is None:
                entries.pop(reference, None)
            else:
                entries[reference] = manifest
        return _Catalog(entries)


class _Catalog:
    def __init__(self, entries: Mapping[str, PinnedReadManifest]) -> None:
        self._entries = dict(entries)

    def find(self, reference: str) -> PinnedReadManifest | None:
        return self._entries.get(reference)


def _document(path: Path) -> dict[str, object]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReadClosureInputError("unreadable_read_closure_record") from exc
    if not isinstance(document, dict):
        raise ReadClosureInputError("invalid_read_closure_record")
    return cast(dict[str, object], document)


def _text(value: object, reason: str) -> str:
    if not isinstance(value, str) or not value:
        raise ReadClosureInputError(reason)
    return value


def load(path: Path = PATH) -> TrustedPins:
    """Rehash and decode the held record before any host or query is opened."""
    document = _document(path)
    if document.get("format") != FORMAT:
        raise ReadClosureInputError("wrong_read_closure_format")
    if document.get("revision") != REVISION:
        raise ReadClosureInputError("wrong_read_closure_revision")
    domains = document.get("domains")
    if not isinstance(domains, dict) or tuple(sorted(cast(dict[str, object], domains))) != tuple(
        sorted(DOMAINS)
    ):
        raise ReadClosureInputError("incomplete_read_closure_record")
    trusted = load_manifest()
    entries: dict[str, dict[Literal["composition", "function"], TrustedPin]] = {}
    for domain in DOMAINS:
        domain_record = cast(dict[str, object], domains)[domain]
        if not isinstance(domain_record, dict):
            raise ReadClosureInputError("invalid_domain_closure")
        spec = trusted.domain(domain)
        role_entries: dict[Literal["composition", "function"], TrustedPin] = {}
        for role in ROLES:
            raw = cast(dict[str, object], domain_record)[role]
            if not isinstance(raw, dict):
                raise ReadClosureInputError("invalid_role_closure")
            record = cast(dict[str, object], raw)
            payload = _text(record.get("payload"), "missing_closure_payload")
            expected_payload = "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
            if expected_payload != record.get("payload_digest"):
                raise ReadClosureInputError("closure_payload_digest_mismatch")
            try:
                manifest = decode_read_manifest(payload)
            except ValueError as exc:
                raise ReadClosureInputError("invalid_closure_manifest") from exc
            if read_manifest_digest(manifest) != record.get("manifest_digest"):
                raise ReadClosureInputError("closure_manifest_digest_mismatch")
            root = (
                declarations.COMPOSITIONS[domain]
                if role == "composition"
                else declarations.FUNCTIONS[domain]
            )
            expected_kind = "Composition" if role == "composition" else "Function"
            reference = spec.composition_pin if role == "composition" else spec.function_pin
            if (
                root != manifest.root.key
                or manifest.root.kind != expected_kind
                or record.get("reference") != reference
            ):
                raise ReadClosureInputError("closure_root_or_reference_mismatch")
            role_entries[role] = TrustedPin(
                reference=reference,
                manifest=manifest,
                manifest_digest=str(record["manifest_digest"]),
                payload_digest=expected_payload,
            )
        entries[domain] = role_entries
    return TrustedPins(entries=entries)


def bind(
    fixture: QueueFixture,
    catalog: ReadClosureCatalog,
    deployments: Sequence[LinkedDeclarations] | None = None,
) -> QueueFixture:
    """Return one host fixture whose direct and Function gates use this catalog."""
    sources = (fixture.linked,) if deployments is None else tuple(deployments)
    query = PinnedSetReadQuery(
        host=fixture.host,
        reference=fixture.spec.composition_pin,
        expected_root=fixture.composition,
        catalog=catalog,
        deployments=sources,
        deployment=fixture.deployment,
        provider=fixture.provider,
    )
    page = cast(FunctionPageContract, fixture.function_contract.result)
    reads = FunctionSetReads(
        host=fixture.host,
        function=fixture.function,
        dependency=fixture.composition,
        permission=f"{fixture.function.identity}.invoke",
        function_reference=fixture.spec.function_pin,
        set_reference=fixture.spec.composition_pin,
        catalog=catalog,
        deployments=sources,
        deployment=fixture.deployment,
        provider=fixture.provider,
        page=page,
        observer=fixture.observer,
    )
    # The fixture's catalog field is private by name but structurally this public
    # host-catalog protocol; the replacement keeps every other host object intact.
    return replace(fixture, catalog=cast(Any, catalog), query=query, reads=reads)


def invoke_damaged(
    fixture: QueueFixture, bound: QueueFixture, trusted: TrustedPins
) -> FunctionResult[object]:
    """Call the public Function gate with a damaged catalog and a sound principal."""
    sound = bind(fixture, trusted.catalog())
    principal = sound.reads.principal(sound.host.snapshot({}))
    if principal is None:
        raise AssertionError("the sound host must still grant the Function principal")
    return call_function(
        published=fixture.published,
        bound=fixture.bound_function,
        linked=fixture.linked,
        principal=principal,
        contract=fixture.function_contract,
        parameters={"cursor": ""},
        set_reads=bound.reads,
    )


def linked_graph(domain: str) -> LinkedDeclarations:
    """Link one domain's reviewed declarations as a separate valid deployment."""
    return link(load_declarations(*declarations.groups(domain)))


def _damaged(manifest: PinnedReadManifest) -> PinnedReadManifest:
    members = list(manifest.members)
    members[0] = replace(members[0], digest="sha256:" + "1" * 64)
    return replace(manifest, members=tuple(members))


def _scenario(
    pins: TrustedPins, domain: str, scenario: str
) -> tuple[ReadClosureCatalog, tuple[LinkedDeclarations, ...], str]:
    own = pins.entries[domain]
    other = next(name for name in DOMAINS if name != domain)
    alternate = (linked_graph(domain), linked_graph(other))
    sole = (linked_graph(domain),)
    if scenario == "positive":
        return pins.catalog(), sole, "both"
    if scenario == "positive_with_alternate":
        return pins.catalog(), alternate, "both"
    if scenario == "missing_composition":
        return pins.catalog(omit=(own["composition"].reference,)), alternate, "direct"
    if scenario == "missing_function":
        return pins.catalog(omit=(own["function"].reference,)), alternate, "function"
    if scenario == "wrong_root_composition":
        return (
            pins.catalog(
                overrides={
                    own["composition"].reference: pins.entries[other]["composition"].manifest
                }
            ),
            alternate,
            "direct",
        )
    if scenario == "wrong_root_function":
        return (
            pins.catalog(
                overrides={own["function"].reference: pins.entries[other]["function"].manifest}
            ),
            alternate,
            "function",
        )
    if scenario == "wrong_digest_composition":
        return (
            pins.catalog(
                overrides={own["composition"].reference: _damaged(own["composition"].manifest)}
            ),
            alternate,
            "direct",
        )
    if scenario == "wrong_digest_function":
        return (
            pins.catalog(overrides={own["function"].reference: _damaged(own["function"].manifest)}),
            alternate,
            "function",
        )
    raise ValueError(f"unknown read closure scenario: {scenario}")


def _error(exc: BaseException) -> dict[str, object]:
    result: dict[str, object] = {"type": type(exc).__name__}
    for name in ("reason", "code", "phase"):
        value = getattr(exc, name, None)
        if value is not None:
            result[name] = str(value)
    return result


def _page(page: object) -> dict[str, object]:
    typed = cast(SetReadPage, page)
    return {
        "keys": [row.key for row in typed.rows],
        "count": typed.count,
        "has_cursor": typed.next_cursor is not None,
    }


def run_case(
    *,
    trusted_path: Path,
    workspace: Path,
    domain: str,
    layout: str,
    scenario: str,
) -> dict[str, object]:
    """Run one named case in this process and return a redacted observation."""
    trusted = load(trusted_path)
    pins = trusted.entries[domain]
    catalog, deployments, mode = _scenario(trusted, domain, scenario)
    fixture = build(domain, layout, workspace / f"{domain}-{layout}-{scenario}")
    try:
        bound = bind(fixture, catalog, deployments)
        observation: dict[str, object] = {
            "domain": domain,
            "layout": layout,
            "scenario": scenario,
            "trusted_digests": {role: pin.manifest_digest for role, pin in pins.items()},
            "selected_pins": catalog_digests(catalog, pins),
        }
        if mode in ("both", "direct"):
            try:
                observation["direct"] = _page(bound.read(queue_request()))
            except Exception as exc:
                observation["direct_error"] = _error(exc)
        if mode in ("both", "function"):
            try:
                result = cast(
                    FunctionResult[FunctionSetPage],
                    bound.invoke() if mode == "both" else invoke_damaged(fixture, bound, trusted),
                )
                observation["function"] = _page(result.value)
                observation["function_definition"] = str(result.provenance.definition)
            except Exception as exc:
                observation["function_error"] = _error(exc)
        if scenario in ("positive", "positive_with_alternate"):
            closure = resolve_read_closure(
                pins["composition"].reference, bound.composition, catalog, deployments
            )
            observation["closure"] = {
                "root": str(closure.manifest.root.key),
                "contract": str(closure.manifest.contract),
                "members": [str(entry.key) for entry in closure.manifest.members],
                "manifest_digest": read_manifest_digest(closure.manifest),
            }
        observation["provider_calls"] = fixture.provider.calls
        observation["handler_sessions"] = fixture.observer.opened
        observation["session_outcomes"] = list(fixture.observer.closed)
        observation["package_origin"] = str(
            Path(cast(str, sys.modules["codology"].__file__)).resolve()
        )
        observation["app_origin"] = str(Path(declarations.__file__).resolve())
        observation["interpreter"] = sys.prefix
        return observation
    finally:
        fixture.close()


def catalog_digests(
    catalog: ReadClosureCatalog, pins: Mapping[Literal["composition", "function"], TrustedPin]
) -> dict[str, str | None]:
    """Identify what the host catalog actually holds for each named reference."""
    result: dict[str, str | None] = {}
    for pin in pins.values():
        manifest = catalog.find(pin.reference)
        result[pin.reference] = None if manifest is None else read_manifest_digest(manifest)
    return result


def main(argv: Sequence[str] | None = None) -> int:
    """Run one case selected by named arguments and print its machine-readable result."""
    args = list(sys.argv[1:] if argv is None else argv)
    trusted_path, workspace, domain, layout, scenario = args
    observation = run_case(
        trusted_path=Path(trusted_path),
        workspace=Path(workspace),
        domain=domain,
        layout=layout,
        scenario=scenario,
    )
    print(json.dumps(observation, sort_keys=True))
    return 0
